#!/usr/bin/env bash
# One Web Data Commons JSON-LD dump file -> lines/<name>.txt with only real-estate type lines and US signals.
# The file counts as done only when curl got the whole file (exit 0) and grep ran (0 = matches, 1 = none).
u=$1; f=$(basename "$u" .gz); d=/workspace/re/lines
[ -s "$d/$f.done" ] && exit 0
curl -s --retry 3 "$u" | zcat 2>/dev/null | grep -aE 'schema\.org/(RealEstateListing|SingleFamilyResidence|House|Apartment|Residence|Accommodation)> <|schema\.org/priceCurrency> "USD"|schema\.org/addressCountry> "(US|USA|United States)"' > "$d/$f.txt"
st=("${PIPESTATUS[@]}")
if [ "${st[0]}" = 0 ] && [ "${st[2]}" -le 1 ]; then
  echo ok > "$d/$f.done"
else
  echo "FAILED $f curl=${st[0]} zcat=${st[1]} grep=${st[2]}" >&2
fi
