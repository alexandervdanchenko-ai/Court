# Settings-only information and mobile download links

The main workspace remains unchanged. The existing Appearance & Support settings
page gains two separate groups: Information and Offers and Apps for Other Devices.
The former is a single local, collapsible informational slot, not advertising
network integration. It persists an explicit hide/show preference and never
contacts external services. No personal phone or email is published.

The second group explicitly distinguishes downloading the mobile clients from
pairing a phone with a PC. Android and iPhone are marked "Скоро" until an official
release page has been approved. No QR, fake link, automatic download or pairing
token is produced before that point.

The immutable release catalog is currently empty. Future release engineering must
verify official published store/landing-page URLs and put the exact approved HTTPS
destination into trusted compiled release configuration (or a separately audited
signed release manifest). Neither settings nor environment variables may supply a
download QR destination. The client accepts only exact catalog entries on approved
distribution hosts, rejects user info, non-HTTPS, unexpected host/port and fragment,
generates QR locally and opens the official page only on an explicit click. The
fixture URL in native tests is never a real release link. Do not enable links until
both store publication and actual QR scanning acceptance have been confirmed.
