# Trusting the root and configuring browsers

Do this only on lab workstations with no path to the real internet. A machine that trusts the Hollownet root accepts any site certificate signed under it.

Every client needs two settings:

1. DNS server: the Hollownet service address.
2. The lab root certificate in the trust store. Download from `http://<any name>/_hn/root.crt`, or copy `state/pki/root/root.crt`.

Status of this page: the Firefox policy keys and the Chrome trust behavior below were checked against vendor documentation in December 2026. Lines marked "verify in lab" come from long-standing practice and still need a run on a lab client.

## Certificate pinning

Chrome enforces built-in pins only for chains that end in a publicly trusted root. A chain ending in a root you installed yourself skips pin checks. Firefox has the same default (`security.cert_pinning.enforcement_level` = 1, verify in lab). So pinning needs no extra switch once the root is installed as a local trust anchor. Do not add the root to a browser's built-in store by patching the browser.

Applications with their own pin sets (some desktop clients and mobile apps) ignore the system store and will fail against Hollownet. Browsers are the supported clients.

## Windows

```powershell
# Elevated PowerShell. Trusts the root for the whole machine.
Invoke-WebRequest http://hollownet.test/_hn/root.crt -OutFile $env:TEMP\hollownet-root.crt
Import-Certificate -FilePath $env:TEMP\hollownet-root.crt -CertStoreLocation Cert:\LocalMachine\Root
```

Chrome and Edge read the Windows Trusted Root Certification Authorities store. Firefox reads it when `ImportEnterpriseRoots` is on (see below).

## Debian and Ubuntu

```sh
curl -o /usr/local/share/ca-certificates/hollownet-root.crt http://hollownet.test/_hn/root.crt
update-ca-certificates
```

This covers curl, wget, Python, and most command line tools. Chrome and Firefox on Linux keep their own stores:

```sh
# Chrome and Chromium, per user (verify in lab)
mkdir -p $HOME/.pki/nssdb
certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n hollownet-root -i /usr/local/share/ca-certificates/hollownet-root.crt
```

## Firefox, all platforms

Create `policies.json`. Linux: `/etc/firefox/policies/policies.json`. Windows: `distribution\policies.json` inside the Firefox install folder.

```json
{
  "policies": {
    "Certificates": {
      "ImportEnterpriseRoots": true,
      "Install": ["/usr/local/share/ca-certificates/hollownet-root.crt"]
    },
    "DNSOverHTTPS": { "Enabled": false, "Locked": true },
    "DisableEncryptedClientHello": true,
    "CaptivePortal": false,
    "DisableAppUpdate": true,
    "DisableTelemetry": true,
    "DontCheckDefaultBrowser": true,
    "Preferences": {
      "security.OCSP.enabled": { "Value": 0, "Status": "locked" }
    }
  }
}
```

Check the result at `about:policies`. On Windows, give the `Install` path with forward slashes or doubled backslashes.

## Chrome and Edge policies

Windows registry under `HKLM\SOFTWARE\Policies\Google\Chrome` (Edge: `HKLM\SOFTWARE\Policies\Microsoft\Edge`). Linux: a JSON file in `/etc/opt/chrome/policies/managed/`.

```json
{
  "DnsOverHttpsMode": "off",
  "QuicAllowed": false,
  "SafeBrowsingProtectionLevel": 0,
  "ComponentUpdatesEnabled": false,
  "MetricsReportingEnabled": false,
  "DefaultBrowserSettingEnabled": false
}
```

Why each one:

- `DnsOverHttpsMode`: secure DNS would bypass the lab DNS server.
- `QuicAllowed`: Chrome does not accept locally added roots for QUIC connections, so HTTP/3 against a lab CA fails and falls back. Turning QUIC off removes the failed attempts.
- The rest stop background requests to services absent from the lab.

Check the result at `chrome://policy`. Policy names: verify in lab against the installed browser version.

## What to expect

- A padlock with no warning on every site.
- The certificate viewer shows the site name, the Hollownet issuing CA, and the Hollownet root.
- Each site shows a different certificate serial number.
