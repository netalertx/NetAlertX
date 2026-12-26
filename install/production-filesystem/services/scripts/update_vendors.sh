#!/usr/bin/env bash
set -euo pipefail

# ------------------------------------------------------------------------------
#  NetAlertX
#  Open Source Network Guard / WIFI & LAN intrusion detector 
#
#  update_vendors.sh - Back module. IEEE Vendors db update
# ------------------------------------------------------------------------------
#  Puche 2021 / 2022+ jokob             support@netalertx.com                GNU GPLv3
# ------------------------------------------------------------------------------

# ----------------------------------------------------------------------
#  Main directories to update:
#    /usr/share/arp-scan
# ----------------------------------------------------------------------

TEMP_FILE="${SYSTEM_SERVICES_RUN_TMP}/ieee-oui.txt.tmp"
DOWNLOAD_FILE="${SYSTEM_SERVICES_RUN_TMP}/ieee-oui.txt.download"
OUTPUT_FILE="${SYSTEM_SERVICES_RUN_TMP}/ieee-oui.txt"

trap 'rm -f "${TEMP_FILE}" "${DOWNLOAD_FILE}"' EXIT

if ! curl --fail --silent --show-error \
	--connect-timeout 15 --max-time 120 \
	--retry 3 --retry-delay 5 --retry-all-errors \
	-o "${DOWNLOAD_FILE}" "https://standards-oui.ieee.org/oui/oui.txt"; then
	echo "ERROR: Failed to download OUI data" >&2
	exit 1
fi

if ! sed -E 's/ *\(base 16\)//' "${DOWNLOAD_FILE}" | \
	awk -F' ' '{printf "%s\t%s\n", $1, substr($0, index($0, $2))}' | \
	sort | \
	awk '{$1=$1; print}' | \
	sort -u | \
	awk -F' ' '{printf "%s\t%s\n", $1, substr($0, index($0, $2))}' \
	> "${TEMP_FILE}"; then
	echo "ERROR: Failed to process OUI data" >&2
	exit 1
fi

# Validate we got actual content (should have hundreds of thousands of lines)
if [ ! -s "${TEMP_FILE}" ] || [ "$(wc -l < "${TEMP_FILE}")" -lt 1000 ]; then
	echo "ERROR: OUI data appears invalid or incomplete" >&2
	exit 1
fi

# Atomic replacement
mv "${TEMP_FILE}" "${OUTPUT_FILE}"
echo "Successfully updated IEEE OUI database ($(wc -l < "${OUTPUT_FILE}") entries)"
