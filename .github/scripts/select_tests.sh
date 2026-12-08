#!/usr/bin/env bash
# Decide which tests a commit needs, and print the decision as a GitHub step output.
#
# Usage: bash .github/scripts/select_tests.sh <base-sha> <head-sha>
#
# Prints `tests=` with one of:
#   all      run the whole suite
#   none     nothing Python changed, so ruff, mypy and pytest have nothing to look at
#   <paths>  the test files that cover the modules which changed
#
# Tests are selected by the mirror in .claude/reference/python-style.md: the module
# src/app/lib/<area>/<module>.py is covered by tests/<area>/test_<module>.py, and a changed test
# file covers itself. Every case the mirror does not settle falls back to the whole suite, because
# a test that is skipped by mistake is worth more lost time than a suite that runs when it need
# not have.

set -euo pipefail

BASE=${1:-}
HEAD=${2:-HEAD}
EMPTY_SHA=0000000000000000000000000000000000000000

# Changing one of these can change how every test behaves, whatever else is in the commit.
SUITE_WIDE='^(pyproject\.toml|uv\.lock|tests/conftest\.py|\.github/|\.claude/hooks/)'

emit() {
  echo "tests=$1"
  if [[ -n ${GITHUB_OUTPUT:-} ]]; then
    echo "tests=$1" >>"$GITHUB_OUTPUT"
  fi
  exit 0
}

# No base to compare against: a new repository, the first push of a branch, or a force push.
if [[ -z $BASE || $BASE == "$EMPTY_SHA" ]] || ! git cat-file -e "$BASE^{commit}" 2>/dev/null; then
  emit all
fi

changed=$(git diff --name-only "$BASE" "$HEAD")

if grep -qE "$SUITE_WIDE" <<<"$changed"; then
  emit all
fi

python_changed=$(grep -E '^(src|tests)/.*\.py$' <<<"$changed" || true)
if [[ -z $python_changed ]]; then
  emit none
fi

selected=()
while IFS= read -r file; do
  case $file in
    tests/*)
      candidate=$file
      ;;
    src/app/lib/*)
      relative=${file#src/app/lib/}
      directory=$(dirname "$relative")
      if [[ $directory == "." ]]; then
        candidate="tests/test_$(basename "$relative")"
      else
        candidate="tests/$directory/test_$(basename "$relative")"
      fi
      ;;
    *)
      emit all # a Python file outside the mirror: nothing here can say what covers it
      ;;
  esac

  # A module with no test file of its own, or a test file this commit deletes, is covered by
  # something the mirror cannot name. The path pattern keeps anything odd out of the pytest call.
  if [[ ! -f $candidate ]] || [[ ! $candidate =~ ^tests/[A-Za-z0-9_./-]+\.py$ ]]; then
    emit all
  fi
  selected+=("$candidate")
done <<<"$python_changed"

emit "$(printf '%s\n' "${selected[@]}" | sort -u | tr '\n' ' ')"
