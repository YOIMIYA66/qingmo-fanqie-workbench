# Vendored browser adapter

Source: https://github.com/rockbenben/fanqie-publisher
Commit: `56b80498d916e910dee11017ef9559ce66c10fce`
File: `fanqie_upload.py` copied as `upstream.py`, unmodified.
License: MIT; see LICENSE in this directory.

The workbench calls the editor, book-list and chapter-readback functions only.
It does not invoke the upstream CLI, draft cleanup, renumbering or bulk retries.
Its own queue owns retry decisions and never treats button disappearance alone as successful publication.
