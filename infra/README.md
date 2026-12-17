# Infrastruktur

VM definition (Terraform, provider `bpg/proxmox`) and Ansible live in a separate, private repo. Only put deploy-related files here (e.g. `pg_dump` backup script, systemd units). No hosts, IPs or secrets.
