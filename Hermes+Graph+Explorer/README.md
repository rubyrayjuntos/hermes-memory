# Moved

Source of truth is now `ui/graph-explorer/` (Vite + React). Built assets land in
`docs/graph/explorer/` and are served at
`http://127.0.0.1:7890/api/librarian/explorer`.

The original `App.tsx` / `index.css` here were the design prototype; keep them
only as a historical reference, or delete after the port settles.

The in-Hermes Graph page (`desktop-plugins/graph-explorer/`) is experimental
and off by default. It does not embed this inspector, and it does not bypass
Hermes's URL guard. Open the URL above in a browser.
