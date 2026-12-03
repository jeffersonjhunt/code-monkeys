"""bin/nfs: Kerberos NFSv4 setup + mount for a workstation. No realm, KDC or server is named in this public repo
(exit 2 without one); settings resolve env > per-machine conf > the `nfs` vault item; the credential is a keytab
(with none and no terminal: exit 3 — the interactive password and --setup prompts are NOT exercised here); krb5.conf is written once and never clobbered when it is
someone else's; a mount is idempotent and always asks for vers=4,sec=krb5. Stub kinit/klist/mount/umount/sudo on
PATH record every call — no real KDC, no real mount.

    uv run --no-project --with pytest pytest -q tests/test_nfs.py
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
NFS = REPO / "bin" / "nfs"

STUBS = {
    # kinit: succeeds (and leaves a ticket) unless $STUB/kinit-fail exists
    "kinit": r'''#!/bin/sh
printf 'kinit %s\n' "$*" >> "$STUB/calls"
[ -e "$STUB/kinit-fail" ] && { echo "kinit: Preauthentication failed" >&2; exit 1; }
for a; do last=$a; done
printf '%s\n' "$last" > "$STUB/ticket"
''',
    "klist": r'''#!/bin/sh
[ -e "$STUB/ticket" ] || exit 1
[ "$1" = "-s" ] || { echo "Credentials cache: API:0"; echo "        Principal: $(cat "$STUB/ticket")"; }
''',
    # mount: no args = list; with args = mount, refused without sudo when $STUB/mount-needs-root exists
    "mount": r'''#!/bin/sh
[ "$#" = 0 ] && { cat "$STUB/mounts" 2>/dev/null; exit 0; }
printf 'mount %s sudo=%s\n' "$*" "${VIA_SUDO:-0}" >> "$STUB/calls"
[ -e "$STUB/mount-fail" ] && { echo "mount_nfs: can't mount: No such file or directory" >&2; exit 32; }
[ -e "$STUB/mount-needs-root" ] && [ "${VIA_SUDO:-0}" != 1 ] && { echo "mount_nfs: Operation not permitted" >&2; exit 1; }
for a; do prev=$last; last=$a; done
if [ "$NFS_OS" = Linux ]; then printf '%s on %s type nfs4 (rw,relatime,vers=4.2,sec=krb5)\n' "$prev" "$last" >> "$STUB/mounts"
else printf '%s on %s (nfs, nodev, nosuid)\n' "$prev" "$last" >> "$STUB/mounts"; fi
''',
    "umount": r'''#!/bin/sh
printf 'umount %s sudo=%s\n' "$*" "${VIA_SUDO:-0}" >> "$STUB/calls"
[ -e "$STUB/umount-busy" ] && { echo "umount: Resource busy" >&2; exit 1; }
: > "$STUB/mounts"
''',
    # launchctl: `print` succeeds only while $STUB/loaded exists; bootstrap/bootout set/clear it
    "launchctl": r'''#!/bin/sh
case "$1" in
  print) [ -e "$STUB/loaded" ]; exit $? ;;
  bootstrap) printf 'launchctl %s\n' "$*" >> "$STUB/calls"
             [ -e "$STUB/bootstrap-fail" ] && { echo "Bootstrap failed: 125: Domain does not support specified action" >&2; exit 125; }
             : > "$STUB/loaded" ;;
  bootout) printf 'launchctl %s\n' "$*" >> "$STUB/calls"; [ -e "$STUB/loaded" ] || exit 3; rm -f "$STUB/loaded" ;;
esac
''',
    "sudo": r'''#!/bin/sh
printf 'sudo %s\n' "$*" >> "$STUB/calls"
VIA_SUDO=1 exec "$@"
''',
}


@pytest.fixture
def env(tmp_path):
    b = tmp_path / "bin"; b.mkdir()
    for name, body in STUBS.items():
        (b / name).write_text(body); (b / name).chmod(0o755)
    home = tmp_path / "home"; home.mkdir()
    vault = tmp_path / "vault-nfs"; vault.mkdir()
    e = {k: v for k, v in os.environ.items() if not k.startswith("NFS_")}
    e.update(PATH=f"{b}:{os.environ['PATH']}", STUB=str(tmp_path), HOME=str(home), USER="alice",
             NFS_VAULT_DIR=str(vault), NFS_KRB5_CONF=str(tmp_path / "etc" / "krb5.conf"),
             NFS_OS="Darwin", NFS_IN_CONTAINER="0", TMPDIR=str(tmp_path),
             NFS_AGENT_DIR=str(tmp_path / "agents"))
    (tmp_path / "etc").mkdir()
    return tmp_path, home, vault, e


def run(args, e, stdin=None):
    r = subprocess.run([str(NFS), *args], capture_output=True, text=True, env=e, input=stdin, timeout=60)
    return r.returncode, r.stdout + r.stderr


def calls(t):
    p = t / "calls"
    return p.read_text() if p.exists() else ""


def vault_conf(vault, extra=""):
    (vault / "nfs.conf").write_text("# fleet\nNFS_REALM=EXAMPLE\nNFS_KDC=kdc.example\nNFS_DOMAIN=example\n"
                                    "NFS_EXPORT_ROOT=/data\n" + extra)


def ready(t, vault, keytab=True):
    """a configured machine: vault conf, a krb5.conf that knows the realm, optionally a keytab"""
    vault_conf(vault)
    (t / "etc" / "krb5.conf").write_text("[libdefaults]\n default_realm = EXAMPLE\n[realms]\n EXAMPLE = {\n }\n")
    if keytab:
        (vault / "user.keytab").write_bytes(b"\x05\x02")


# ---------------------------------------------------------------- config ---

def test_no_config_is_exit_2_and_names_no_host(env):
    t, home, vault, e = env
    for args in (["--login"], ["--mount", "files.example/Software", str(t / "m")], ["--setup"]):
        rc, out = run(args, e, stdin="")
        assert rc == 2 and "no realm/KDC configured" in out, (args, out)
    assert calls(t) == ""                                   # nothing was attempted


def test_config_precedence_env_over_machine_conf_over_vault(env):
    t, home, vault, e = env
    ready(t, vault)
    rc, out = run(["--status"], e)
    assert "realm EXAMPLE" in out and "(vault)" in out, out
    d = home / ".config" / "code-monkeys"; d.mkdir(parents=True)
    (d / "nfs.conf").write_text("NFS_REALM=MACHINE\nNFS_KDC=kdc.machine\n")
    rc, out = run(["--status"], e)
    assert "realm MACHINE, kdc kdc.machine" in out and str(d / "nfs.conf") in out, out
    rc, out = run(["--status"], dict(e, NFS_REALM="ENVR", NFS_KDC="kdc.env"))
    assert "realm ENVR, kdc kdc.env (from environment)" in out, out


def test_conf_is_parsed_not_sourced(env):
    t, home, vault, e = env
    ready(t, vault)
    (vault / "nfs.conf").write_text("NFS_REALM=EXAMPLE\nNFS_KDC=kdc.example\ntouch %s\nNFS_DOMAIN=$(touch %s)\n"
                                    % (t / "pwned1", t / "pwned2"))
    run(["--status"], e); run(["--login"], e)
    assert not (t / "pwned1").exists() and not (t / "pwned2").exists()


# ------------------------------------------------------------ credential ---

def test_login_uses_the_keytab_and_default_principal(env):
    t, home, vault, e = env
    ready(t, vault)
    rc, out = run(["--login"], e)
    assert rc == 0, out
    assert f"kinit -k -t {vault / 'user.keytab'} alice@EXAMPLE" in calls(t)


def test_keytab_precedence_and_principal_override(env):
    t, home, vault, e = env
    ready(t, vault)
    d = home / ".config" / "code-monkeys"; d.mkdir(parents=True)
    (d / "nfs.keytab").write_bytes(b"\x05\x02")
    (vault / "nfs.conf").write_text((vault / "nfs.conf").read_text() + "NFS_PRINCIPAL=bob@EXAMPLE\n")
    run(["--login"], e)
    assert f"kinit -k -t {d / 'nfs.keytab'} bob@EXAMPLE" in calls(t)
    other = t / "other.keytab"; other.write_bytes(b"\x05\x02")
    run(["--login"], dict(e, NFS_KEYTAB=str(other)))
    assert f"kinit -k -t {other} bob@EXAMPLE" in calls(t)


def test_no_keytab_and_no_terminal_is_exit_3_and_never_calls_kinit(env):
    t, home, vault, e = env
    ready(t, vault, keytab=False)
    rc, out = run(["--login"], e, stdin="")
    assert rc == 3 and "no keytab found and no terminal" in out, out
    assert "kinit" not in calls(t)


def test_a_refused_keytab_fails_and_shows_why(env):
    t, home, vault, e = env
    ready(t, vault)
    (t / "kinit-fail").write_text("")
    rc, out = run(["--login"], e)
    assert rc == 1 and "Preauthentication failed" in out and "stale" in out, out


# ----------------------------------------------------------------- setup ---

def test_setup_writes_krb5_conf_then_takes_a_ticket_and_is_idempotent(env):
    t, home, vault, e = env
    vault_conf(vault); (vault / "user.keytab").write_bytes(b"\x05\x02")
    rc, out = run(["--setup"], e)
    assert rc == 0, out
    k = (t / "etc" / "krb5.conf").read_text()
    assert "default_realm = EXAMPLE" in k and "kdc = kdc.example" in k and ".example = EXAMPLE" in k
    assert "dns_lookup_kdc = false" in k and k.startswith("# managed by code-monkeys")
    assert "kinit -k -t" in calls(t)
    before = k
    rc, out = run(["--setup"], e)
    assert rc == 0 and "left as it is" in out, out
    assert (t / "etc" / "krb5.conf").read_text() == before


def test_setup_never_clobbers_a_foreign_krb5_conf(env):
    t, home, vault, e = env
    vault_conf(vault); (vault / "user.keytab").write_bytes(b"\x05\x02")
    foreign = "[libdefaults]\n default_realm = OTHER.ORG\n"
    (t / "etc" / "krb5.conf").write_text(foreign)
    rc, out = run(["--setup"], e)
    assert rc == 1 and "is not ours" in out, out
    assert (t / "etc" / "krb5.conf").read_text() == foreign
    assert "kinit" not in calls(t)
    rc, out = run(["--setup", "--force"], e)                  # the stated way out, with a backup
    assert rc == 0, out
    assert "default_realm = EXAMPLE" in (t / "etc" / "krb5.conf").read_text()
    assert (t / "etc" / "krb5.conf.bak").read_text() == foreign


def test_setup_leaves_a_hand_written_krb5_conf_that_already_knows_the_realm(env):
    t, home, vault, e = env
    ready(t, vault)
    hand = (t / "etc" / "krb5.conf").read_text()
    rc, out = run(["--setup", "--force"], e)                  # --force replaces only OUR file or a wrong one
    assert rc == 0 and "left as it is" in out, out
    assert (t / "etc" / "krb5.conf").read_text() == hand


def test_setup_uses_sudo_when_the_target_is_not_writable(env):
    t, home, vault, e = env
    vault_conf(vault); (vault / "user.keytab").write_bytes(b"\x05\x02")
    if os.geteuid() == 0:
        pytest.skip("root can write anywhere; the sudo branch is unreachable")
    (t / "etc").chmod(0o555)
    try:
        rc, out = run(["--setup"], e)
    finally:
        (t / "etc").chmod(0o755)
    assert "sudo install -m 644" in calls(t), out             # the stub sudo cannot write either; the ask is the point


# ----------------------------------------------------------------- mount ---

def test_mount_maps_server_path_through_the_export_root_and_asks_for_v4_krb5(env):
    t, home, vault, e = env
    ready(t, vault)
    target = t / "NFS" / "Software"
    rc, out = run(["--mount", "files.example/Software", str(target)], e)
    assert rc == 0, out
    assert target.is_dir()
    c = calls(t)
    assert f"mount -t nfs -o vers=4,sec=krb5 files.example:/data/Software {target} sudo=0" in c, c
    assert c.index("kinit") < c.index("mount -t nfs")         # the ticket comes first


def test_mount_path_forms(env):
    t, home, vault, e = env
    ready(t, vault)
    (vault / "nfs.conf").write_text((vault / "nfs.conf").read_text() + "NFS_EXPORT_ROOT[other.example]=/srv/x/\n")
    cases = {
        "files.example/Media/Films/": "files.example:/data/Media/Films",
        "other.example/Stuff": "other.example:/srv/x/Stuff",              # the per-server root wins
        "files.example:/exports/raw": "files.example:/exports/raw",      # explicit form: no root applied
    }
    for i, (spec, want) in enumerate(cases.items()):
        rc, out = run(["--mount", spec, str(t / f"m{i}")], e)
        assert rc == 0 and f" {want} " in calls(t), (spec, out, calls(t))
    for bad in ("justaserver", "files.example/../etc", "/Software"):
        rc, out = run(["--mount", bad, str(t / "bad")], e)
        assert rc == 2, (bad, out)
    assert "bad" not in calls(t)


def test_mount_is_idempotent_and_refuses_a_target_holding_something_else(env):
    t, home, vault, e = env
    ready(t, vault)
    target = t / "m"
    assert run(["--mount", "files.example/Software", str(target)], e)[0] == 0
    n = calls(t).count("mount -t nfs")
    rc, out = run(["--mount", "files.example/Software", str(target)], e)
    assert rc == 0 and "already on" in out and calls(t).count("mount -t nfs") == n, out
    rc, out = run(["--mount", "files.example/Media", str(target)], e)
    assert rc == 1 and "already has files.example:/data/Software" in out, out
    assert calls(t).count("mount -t nfs") == n


def test_mount_falls_back_to_sudo_on_macos_and_goes_straight_to_it_on_linux(env):
    t, home, vault, e = env
    ready(t, vault)
    (t / "mount-needs-root").write_text("")
    rc, out = run(["--mount", "files.example/Software", str(t / "a")], e)
    c = calls(t)
    assert rc == 0 and "sudo=0" in c and "sudo=1" in c, (out, c)
    (t / "calls").unlink()
    rc, out = run(["--mount", "files.example/Media", str(t / "b")], dict(e, NFS_OS="Linux"))
    c = calls(t)
    assert rc == 0 and "sudo=1" in c and "sudo=0" not in c, (out, c)


def test_mount_without_krb5_conf_points_at_setup_and_mounts_nothing(env):
    t, home, vault, e = env
    vault_conf(vault); (vault / "user.keytab").write_bytes(b"\x05\x02")
    rc, out = run(["--mount", "files.example/Software", str(t / "m")], e)
    assert rc == 1 and "--setup" in out and "mount -t nfs" not in calls(t), out


def test_a_failed_mount_is_reported_as_failed(env):
    t, home, vault, e = env
    ready(t, vault)
    (t / "mount-fail").write_text("")
    rc, out = run(["--mount", "files.example/Software", str(t / "m")], e)
    assert rc == 1 and "failed" in out and "NFSv4 + Kerberos only" in out, out


def test_umount(env):
    t, home, vault, e = env
    ready(t, vault)
    target = t / "m"
    rc, out = run(["--umount", str(target)], e)
    assert rc == 0 and "nothing is mounted" in out and "umount" not in calls(t), out
    run(["--mount", "files.example/Software", str(target)], e)
    rc, out = run(["--umount", str(target)], e)
    assert rc == 0 and f"umount {target}" in calls(t), out


# ------------------------------------------------------- status / guards ---

def test_status_names_each_missing_piece_and_exits_1(env):
    t, home, vault, e = env
    rc, out = run(["--status"], e)
    assert rc == 1 and "config:    MISSING" in out, out
    vault_conf(vault)
    rc, out = run(["--status"], e)
    assert rc == 1 and "krb5.conf: MISSING" in out and "ticket:    NONE" in out and "keytab:    none" in out, out
    ready(t, vault)
    run(["--login"], e)
    run(["--mount", "files.example/Software", str(t / "m")], e)
    rc, out = run(["--status"], e)
    assert rc == 0 and "ticket:    valid" in out and "files.example:/data/Software on" in out, out


def test_refused_inside_a_container(env):
    t, home, vault, e = env
    ready(t, vault)
    for args in (["--setup"], ["--mount", "files.example/Software", str(t / "m")], ["--umount", str(t / "m")]):
        rc, out = run(args, dict(e, NFS_IN_CONTAINER="1"))
        assert rc == 1 and "container" in out, (args, out)
    assert calls(t) == ""


def test_usage_errors_are_exit_2(env):
    t, home, vault, e = env
    for args in ([], ["--bogus"], ["--mount", "only-one"], ["--umount"], ["--login", "x"]):
        assert run(args, e)[0] == 2, args


def test_runs_under_the_macos_system_bash_feature_set():
    """macOS ships bash 3.2 and the fleet Macs have no other: no associative arrays, mapfile, ${x,,} or &>>."""
    src = NFS.read_text()
    for banned in ("declare -A", "local -A", "mapfile", "readarray", ",,}", "^^}", "&>>", "|&"):
        assert banned not in src, banned


# ------------------------------------------------- review round 1 (each was a defect) ---

def test_conf_forms_written_by_hand_are_read_and_a_missing_kdc_is_flagged(env):
    t, home, vault, e = env
    ready(t, vault)
    (vault / "nfs.conf").write_text('export NFS_REALM="EXAMPLE"\nNFS_KDC = kdc.example\nNFS_EXPORT_ROOT=\'/data\'\n')
    rc, out = run(["--status"], e)
    assert "realm EXAMPLE, kdc kdc.example" in out, out
    run(["--mount", "files.example/Software", str(t / "m")], e)
    assert " files.example:/data/Software " in calls(t)
    (vault / "nfs.conf").write_text("NFS_REALM=EXAMPLE\n")
    rc, out = run(["--status"], e)
    assert rc == 1 and "NFS_KDC is MISSING" in out, out


def test_a_value_that_is_not_a_plain_name_is_exit_2_before_anything_runs(env):
    t, home, vault, e = env
    ready(t, vault)
    for bad in ("MY REALM", "A+B", "X;touch y", "$(id)"):
        for args in (["--setup"], ["--login"], ["--mount", "files.example/S", str(t / "m")]):
            rc, out = run(args, dict(e, NFS_REALM=bad))
            assert rc == 2 and "not a plain name" in out, (bad, args, out)
    assert calls(t) == ""


def test_the_realm_is_compared_as_a_string_not_a_pattern(env):
    t, home, vault, e = env
    vault_conf(vault); (vault / "user.keytab").write_bytes(b"\x05\x02")
    (vault / "nfs.conf").write_text("NFS_REALM=EXAMPLE.ORG\nNFS_KDC=kdc.example\n")
    (t / "etc" / "krb5.conf").write_text("[libdefaults]\n default_realm = EXAMPLEXORG\n[realms]\n EXAMPLEXORG = {\n }\n")
    rc, out = run(["--status"], e)
    assert rc == 1 and "does not set realm EXAMPLE.ORG" in out, out
    (t / "etc" / "krb5.conf").write_text("[libdefaults]\n\tdefault_realm=EXAMPLE.ORG\n[realms]\n\tEXAMPLE.ORG = {\n }\n")
    rc, out = run(["--status"], e)
    assert "knows the realm" in out, out


def test_a_second_force_keeps_the_copy_of_the_original(env):
    t, home, vault, e = env
    vault_conf(vault); (vault / "user.keytab").write_bytes(b"\x05\x02")
    foreign = "[libdefaults]\n default_realm = OTHER.ORG\n"
    (t / "etc" / "krb5.conf").write_text(foreign)
    assert run(["--setup", "--force"], e)[0] == 0
    assert run(["--setup", "--force"], e)[0] == 0
    assert (t / "etc" / "krb5.conf.bak").read_text() == foreign


def test_a_ticket_for_someone_else_does_not_count(env):
    t, home, vault, e = env
    ready(t, vault)
    (t / "ticket").write_text("mallory@ELSEWHERE\n")
    rc, out = run(["--status"], e)
    assert rc == 1 and "for mallory@ELSEWHERE, not alice@EXAMPLE" in out, out
    rc, out = run(["--mount", "files.example/Software", str(t / "m")], e)
    c = calls(t)
    assert rc == 0 and "alice@EXAMPLE" in c and c.index("kinit") < c.index("mount -t nfs"), (out, c)
    n = c.count("kinit")
    run(["--mount", "files.example/Media", str(t / "m2")], e)      # now it IS ours: no second kinit
    assert calls(t).count("kinit") == n


def test_kinit_errors_leave_no_temp_file(env):
    t, home, vault, e = env
    ready(t, vault)
    (t / "kinit-fail").write_text("")
    run(["--login"], e)
    assert not [p.name for p in t.iterdir() if p.name.startswith("nfs-kinit")]


def test_a_target_that_cannot_be_entered_is_still_found_in_the_mount_table(env):
    t, home, vault, e = env
    if os.geteuid() == 0:
        pytest.skip("root can enter any directory")
    ready(t, vault)
    target = t / "locked"; target.mkdir()
    (t / "mounts").write_text(f"files.example:/data/Software on {target} (nfs, nodev)\n")
    target.chmod(0)
    try:
        rc, out = run(["--umount", str(target)], e)
        assert rc == 0 and f"umount {target} " in calls(t), (out, calls(t))
        (t / "mounts").write_text(f"files.example:/data/Software on {target} (nfs, nodev)\n")
        rc, out = run(["--mount", "files.example/Software", str(target)], e)
        assert rc == 0 and "already on" in out, out
    finally:
        target.chmod(0o755)


def test_a_mount_point_that_merely_starts_with_the_target_is_not_it(env):
    t, home, vault, e = env
    ready(t, vault)
    target = t / "a"
    (t / "mounts").write_text(f"files.example:/data/Other on {target} b (nfs, nodev)\n")
    rc, out = run(["--umount", str(target)], e)
    assert rc == 0 and "nothing is mounted" in out and "umount" not in calls(t), out
    rc, out = run(["--mount", "files.example/Software", str(target)], e)
    assert rc == 0 and "mount -t nfs" in calls(t), out


def test_linux_mount_table_format(env):
    t, home, vault, e = env
    ready(t, vault)
    e = dict(e, NFS_OS="Linux")
    target = t / "m"
    assert run(["--mount", "files.example/Software", str(target)], e)[0] == 0
    assert " type nfs4 " in (t / "mounts").read_text()
    n = calls(t).count("mount -t nfs")
    rc, out = run(["--mount", "files.example/Software", str(target)], e)
    assert rc == 0 and "already on" in out and calls(t).count("mount -t nfs") == n, out
    rc, out = run(["--status"], e)
    assert f"files.example:/data/Software on {target} type nfs4" in out, out
    rc, out = run(["--umount", str(target)], e)
    assert rc == 0 and f"umount {target} sudo=1" in calls(t), out


def test_macos_does_not_reach_for_sudo_when_the_failure_is_not_about_privilege(env):
    t, home, vault, e = env
    ready(t, vault)
    (t / "mount-fail").write_text("")
    rc, out = run(["--mount", "files.example/Nope", str(t / "m")], e)
    assert rc == 1 and "No such file or directory" in out, out       # the first error is shown, not swallowed
    assert "sudo" not in calls(t).replace("sudo=0", "")


def test_a_failed_umount_is_exit_1(env):
    t, home, vault, e = env
    ready(t, vault)
    target = t / "m"
    run(["--mount", "files.example/Software", str(target)], e)
    (t / "umount-busy").write_text("")
    rc, out = run(["--umount", str(target)], e)
    assert rc == 1 and "Resource busy" in out and "failed" in out, out
    assert "sudo" not in calls(t).replace("sudo=0", "")              # busy is not a privilege problem


def test_explicit_form_is_normalised_so_a_trailing_slash_stays_idempotent(env):
    t, home, vault, e = env
    ready(t, vault)
    target = t / "m"
    assert run(["--mount", "files.example:/exports/raw/", str(target)], e)[0] == 0
    assert f" files.example:/exports/raw {target} " in calls(t)
    rc, out = run(["--mount", "files.example:/exports/raw//", str(target)], e)
    assert rc == 0 and "already on" in out, out


def test_mount_opts_come_from_config(env):
    t, home, vault, e = env
    ready(t, vault)
    run(["--mount", "files.example/Software", str(t / "m")], dict(e, NFS_MOUNT_OPTS="vers=4.2,sec=krb5p"))
    assert "mount -t nfs -o vers=4.2,sec=krb5p files.example:/data/Software" in calls(t)


def test_the_target_is_never_entered_so_a_hung_mount_cannot_hang_us(env):
    """Found on a real Mac: a krb5 mount whose ticket lapsed overnight is 'not responding', and cd into it blocks
    forever. The target is located through its parent and the mount table only."""
    t, home, vault, e = env
    ready(t, vault)
    src = NFS.read_text()
    body = src[src.index("abs() {"):src.index("mounted_source()")]
    assert 'cd "$p"' not in body and '-d "$p"' not in body
    real = t / "real"; real.mkdir(); (t / "link").symlink_to(real)       # the parent IS resolved
    run(["--mount", "files.example/Software", str(t / "link" / "m")], e)
    assert f" {real / 'm'} " in calls(t), calls(t)


def test_status_flags_a_mount_that_has_stopped_responding(env):
    t, home, vault, e = env
    ready(t, vault)
    run(["--login"], e)
    (t / "bin" / "nfsstat").write_text("#!/bin/sh\ncat <<EOF\n/Users/a/NFS/One from files.example:/data/One\n"
                                       "     Status flags: 0x0\n/Users/a/NFS/Two from files.example:/data/Two\n"
                                       "     Status flags: 0x2,not responding\nEOF\n")
    (t / "bin" / "nfsstat").chmod(0o755)
    rc, out = run(["--status"], e)
    assert rc == 1 and "NOT RESPONDING: /Users/a/NFS/Two" in out and "NOT RESPONDING: /Users/a/NFS/One" not in out, out


def test_umount_force_passes_f(env):
    t, home, vault, e = env
    ready(t, vault)
    target = t / "m"
    run(["--mount", "files.example/Software", str(target)], e)
    rc, out = run(["--umount", "--force", str(target)], e)
    assert rc == 0 and f"umount -f {target} " in calls(t), (out, calls(t))


# ------------------------------------------------------------- autorenew ---

def test_autorenew_on_installs_and_loads_an_agent_that_runs_login(env):
    import plistlib
    t, home, vault, e = env
    ready(t, vault)
    rc, out = run(["--autorenew", "status"], e)
    assert rc == 1 and "autorenew: off" in out, out
    rc, out = run(["--autorenew", "on"], e)
    assert rc == 0, out
    plist = t / "agents" / "code-monkeys.nfs-renew.plist"
    d = plistlib.loads(plist.read_bytes())                         # it is a real, parseable plist
    assert d["ProgramArguments"] == ["/bin/bash", str(NFS.resolve()), "--login"]
    assert d["RunAtLoad"] is True and 0 < d["StartInterval"] <= 5 * 3600     # at least two tries per 10h ticket
    assert f"launchctl bootstrap gui/{os.getuid()} {plist}" in calls(t)
    assert run(["--autorenew", "status"], e)[0] == 0
    assert "autorenew: on" in run(["--status"], e)[1]
    rc, out = run(["--autorenew", "on"], e)                        # a re-run reloads: bootout, then bootstrap
    c = calls(t)
    assert rc == 0 and c.count("launchctl bootstrap") == 2 and "launchctl bootout" in c, c
    rc, out = run(["--autorenew", "off"], e)
    assert rc == 0 and not plist.exists() and not (t / "loaded").exists(), out
    assert "autorenew: off" in run(["--status"], e)[1]


def test_autorenew_refusals(env):
    t, home, vault, e = env
    ready(t, vault, keytab=False)
    rc, out = run(["--autorenew", "on"], e)
    assert rc == 3 and "needs a keytab" in out, out                # an agent cannot answer a password prompt
    (vault / "user.keytab").write_bytes(b"\x05\x02")
    rc, out = run(["--autorenew", "on"], dict(e, NFS_OS="Linux"))
    assert rc == 2 and "macOS only" in out, out
    rc, out = run(["--autorenew", "on"], dict(e, NFS_IN_CONTAINER="1"))
    assert rc == 1 and "container" in out, out
    assert not (t / "agents").exists() and "launchctl" not in calls(t)
    for args in (["--autorenew"], ["--autorenew", "maybe"], ["--autorenew", "on", "x"]):
        assert run(args, e)[0] == 2, args


def test_autorenew_reports_a_load_failure_and_installed_but_not_loaded(env):
    t, home, vault, e = env
    ready(t, vault)
    (t / "bootstrap-fail").write_text("")
    rc, out = run(["--autorenew", "on"], e)
    assert rc == 1 and "could not load" in out and "Bootstrap failed" in out, out
    rc, out = run(["--autorenew", "status"], e)
    assert rc == 1 and "NOT loaded" in out, out
