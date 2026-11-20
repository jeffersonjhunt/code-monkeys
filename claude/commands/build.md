Build the specified primate image (or all images if none specified) LOCALLY, for this host's arch only.

Run from the `primates/` directory using the Makefile. If the user specifies an image name, run `make <name>.build`. Otherwise, run `make all`.

Before building, check that the Dockerfile exists for the requested target. Report the build output to the user.

This only produces local `<name>:latest` images; it publishes nothing. To rebuild and publish the family to the fleet
registry for both arches (CPU chain per arch, `cuda-*` on GPU hosts, multi-arch `:latest`), use the `primate-refresh`
skill instead.

$ARGUMENTS
