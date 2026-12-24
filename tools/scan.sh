#!/bin/bash
# Looks for what must not go out: secrets in any commit, dangerous settings of the workflows, mistakes in the
# container files, and known vulnerabilities in the libraries and images that the lab builds. The pipeline runs
# it on every push and once a week, because new vulnerabilities turn up without a change. make scan runs it here.
#
# Only findings that are serious and have a fix count. An exception has its reason beside it, in .gitleaksignore
# or .trivyignore.yaml, and one for a vulnerability also has the day on which it ends.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

GITLEAKS=8.30.1
GITLEAKS_SHA256=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb
TRIVY=0.77.0
TRIVY_SHA256=c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6
ZIZMOR=1.33.1

scanners=${XDG_CACHE_HOME:-$HOME/.cache}/bank-ops-lab/scanners
found=()

fetch() { # NAME VERSION URL SHA256: a published scanner, checked and unpacked, once
  local dir=$scanners/$1-$2 archive
  [ -x "$dir/$1" ] && return
  mkdir -p "$dir"
  archive=$dir/archive.tar.gz
  curl -sSfL --retry 3 -o "$archive" "$3"
  echo "$4  $archive" | sha256sum --check --quiet || {
    rm "$archive"
    echo "$3 is not the file that this script expects" >&2
    exit 1
  }
  tar -xzf "$archive" -C "$dir" "$1"
  rm "$archive"
}

look() { # TITLE COMMAND...: goes on after a finding, so that one run shows them all
  printf '\n== %s\n' "$1"
  "${@:2}" || found+=("$1")
}

vulnerabilities() { # WHAT... : the serious ones that have a fix
  "$scanners/trivy-$TRIVY/trivy" "$@" --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 \
    --ignorefile .trivyignore.yaml --quiet --no-progress
}

image() { # DIRECTORY: builds the image of a service and looks into it
  local archive
  archive=$(mktemp --suffix .tar)
  podman build --quiet --pull=newer --tag "localhost/scan/$(basename "$1")" "$1"
  podman save --quiet --format docker-archive --output "$archive" "localhost/scan/$(basename "$1")"
  vulnerabilities image --scanners vuln --input "$archive" || { rm "$archive"; return 1; }
  rm "$archive"
}

releases=https://github.com
fetch gitleaks "$GITLEAKS" \
  "$releases/gitleaks/gitleaks/releases/download/v$GITLEAKS/gitleaks_${GITLEAKS}_linux_x64.tar.gz" "$GITLEAKS_SHA256"
fetch trivy "$TRIVY" \
  "$releases/aquasecurity/trivy/releases/download/v$TRIVY/trivy_${TRIVY}_Linux-64bit.tar.gz" "$TRIVY_SHA256"

look "Secrets, in every commit" "$scanners/gitleaks-$GITLEAKS/gitleaks" git --redact --no-banner --verbose .
look "The workflows" uvx --quiet "zizmor@$ZIZMOR" --offline --quiet --min-severity medium .github/workflows
look "Libraries and container files" vulnerabilities fs --scanners vuln,misconfig \
  --skip-dirs '**/.venv' --skip-dirs '**/target' --skip-dirs dist .
for service in services/*/; do
  look "The image of $(basename "$service")" image "$service"
done

printf '\n'
if [ "${#found[@]}" -gt 0 ]; then
  printf 'Found something: %s\n' "$(printf '%s; ' "${found[@]}" | sed 's/; $//')"
  exit 1
fi
echo "Nothing found."
