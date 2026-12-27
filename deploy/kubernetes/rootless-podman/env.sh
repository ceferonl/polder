# shellcheck shell=bash
# SPDX-License-Identifier: MPL-2.0
# Sourced by every kind recipe line, with bash and from the repo root.
# Always sets SRDP_KIND_CONFIG. On Linux with rootless Podman it also selects the docker shim, an own kubeconfig and
# the loopback address of the cluster. It changes nothing else on any other host, and it always returns 0.

_srdp_kind_env() {
	export SRDP_KIND_CONFIG=deploy/kubernetes/kind-config.yaml
	[ "$(uname -s)" = Linux ] || return 0

	local _srdp_host="${DOCKER_HOST:-}" _srdp_socket _srdp_server _srdp_bin
	if [ -z "$_srdp_host" ] && ! docker version >/dev/null 2>&1; then
		_srdp_socket="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/podman/podman.sock"
		[ ! -S "$_srdp_socket" ] || _srdp_host="unix://$_srdp_socket"
	fi

	# An empty DOCKER_HOST means the default server to the Docker CLI.
	_srdp_server=$(DOCKER_HOST="$_srdp_host" docker version --format '{{json .Server.Components}}' 2>/dev/null) || return 0
	[[ $_srdp_server == *'Podman Engine'* ]] || return 0
	_srdp_server=$(DOCKER_HOST="$_srdp_host" docker info --format '{{json .SecurityOptions}}' 2>/dev/null) || return 0
	[[ $_srdp_server == *name=rootless* ]] || return 0

	[ -z "$_srdp_host" ] || export DOCKER_HOST="$_srdp_host"
	export SRDP_KIND_CONFIG=deploy/kubernetes/rootless-podman/kind-config.yaml
	export KUBECONFIG="${SRDP_KIND_KUBECONFIG:-$HOME/.kube/srdp-kind.yaml}"
	export SRDP_ZITADEL_ADDRESS=127.0.0.2
	_srdp_bin="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null && pwd -P)/bin"
	[[ $PATH == "$_srdp_bin":* ]] || export PATH="$_srdp_bin:$PATH"
}

_srdp_kind_env
unset -f _srdp_kind_env
