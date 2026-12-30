#!/bin/sh
# Brief section 4.6 — no Tailwind arbitrary color values; palette tokens only.
if grep -rnE '\[(#|rgb|hsl|oklch|lab\(|lch\()' src --include='*.tsx' --include='*.ts'; then
  echo 'error: arbitrary color values found above — use the tokens in src/tokens.css' >&2
  exit 1
fi
echo 'tokens: ok'
