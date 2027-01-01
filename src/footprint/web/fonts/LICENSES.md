# Fonts

Latin subsets of these families, downloaded from Google Fonts on 2026-11-12 and served from the site itself
(no request to Google at page load). All are open-source fonts that may be redistributed:

- Barlow Semi Condensed: SIL Open Font License 1.1 (https://fonts.google.com/specimen/Barlow+Semi+Condensed/license)
- IBM Plex Sans, IBM Plex Mono: SIL Open Font License 1.1 (https://github.com/IBM/plex/blob/master/LICENSE.txt)
- Roboto, Roboto Mono: SIL Open Font License 1.1 (https://fonts.google.com/specimen/Roboto/license)

File names are `<family>-<sha256[:8]>.woff2`, and the stylesheet is `fonts-<sha256[:8]>.css`, so browsers may cache
them for a year. To change fonts, add new files (new hashes) and point the pages' <link> at the new stylesheet.
