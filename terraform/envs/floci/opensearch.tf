resource "aws_opensearch_domain" "documents" {
  domain_name    = var.opensearch_domain
  engine_version = "OpenSearch_2.11"

  cluster_config {
    instance_type  = "t3.small.search"
    instance_count = 1
  }

  ebs_options {
    ebs_enabled = true
    volume_type = "gp3"
    volume_size = 10
  }

  # Floci emula el plano de control con un subconjunto de campos. Evitamos
  # que los valores por defecto del provider generen diffs permanentes.
  lifecycle {
    ignore_changes = [
      access_policies,
      advanced_options,
      advanced_security_options,
      auto_tune_options,
      cognito_options,
      domain_endpoint_options,
      encrypt_at_rest,
      node_to_node_encryption,
      off_peak_window_options,
      software_update_options,
      snapshot_options,
      vpc_options,
    ]
  }
}
