# Custom pages and files

Place operator-supplied content here to serve it verbatim in the simulation.

```
custom/<host>/<path>        served at https://<host>/<path>
custom/<host>/index.html    served at https://<host>/
custom/routes.json          optional per-URL content type, status, download, headers
```

See the project README, "Custom pages". Nothing in this folder is committed to the
repository: it holds scenario content, including payloads for controlled exercises,
and belongs only in your isolated lab.
