# Security

Hollownet answers for every domain name and issues a trusted-looking certificate for each one. Run it only on an isolated lab network.

- Never install a Hollownet root certificate on a machine you use on the real internet. Anyone holding the matching keys could impersonate any site to that machine.
- Each deployment creates its own certificate authority. Keys live under `state/pki/` and never belong in a repository.
- Move `state/pki/root/root.key` off the service host after `pki init`. The service needs only the issuing key.
- Forms accept nothing and store nothing. Request bodies are discarded.
- Mirrored site packs hold third-party content. Keep them out of any public repository.

Report a vulnerability through the repository's private security advisory form. Do not open a public issue for a vulnerability.
