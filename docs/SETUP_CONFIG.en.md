# Initial site configuration

[한국어](SETUP_CONFIG.md) · [English documentation](../README.en.md#documentation)

`installer.setup_config` collects the internal domain, administrator hostname label, server ID and display name, private IPv4 address, and optional Developer Portal and Showcase hostnames. Administrator email, passwords, tokens, and keys belong outside this JSON.

```sh
python3 -m installer.setup_config /tmp/gyulab-site.json
python3 -m installer.preflight /tmp/gyulab-site.json
python3 installer/render_config.py /tmp/gyulab-site.json /tmp/gyulab-rendered
```

Use a new output file in an existing directory outside the source tree. The configuration collector refuses to overwrite existing files. Use a stable private IPv4 address when preparing a full installation.

The rendering command writes configuration files for inspection. To generate and verify installation staging and then install GyuLab, follow the [installation guide](INSTALL_GUIDE.en.md). The installer prompts separately for the initial administrator account, and the first sign-in requires MFA enrollment.
