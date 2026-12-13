# Sourced by .github/workflows/publish.yml (and tests/test_build_site.py).
# parse_source_tokens TOKEN...: the tokens of a sources.txt line after "owner/repo", in any order: "keep=N" sets
# $keep, any other token is the package identifier and sets $ident. Both are empty when not given.
parse_source_tokens() {
  ident=""
  keep=""
  local tok
  for tok in "$@"; do
    case "$tok" in
      keep=*) keep="${tok#keep=}" ;;
      *) ident="$tok" ;;
    esac
  done
}
