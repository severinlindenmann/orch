# Renders the fleet cloud-init template with OpenTofu's own templatefile, as a Terraform user would (walk.sh).
variable "fleet_yaml" { type = string }
variable "bootstrap_env" {
  type      = string
  sensitive = true
}
variable "template" { type = string }

output "user_data" {
  sensitive = true
  value = templatefile(var.template, {
    fleet_yaml    = file(var.fleet_yaml)
    bootstrap_env = var.bootstrap_env
    uv_version    = "0.14.0"
    uv_sha256 = {
      x86_64  = "5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9"
      aarch64 = "8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef"
    }
  })
}
