resource "aws_elasticache_replication_group" "cache" {
  replication_group_id = var.cache_replication_group
  description          = "Cache local del agente farmaceutico"

  engine    = var.cache_engine
  node_type = var.cache_node_type
  port      = var.cache_port

  # Un nodo primario sin réplicas: suficiente para local y staging inicial.
  num_cache_clusters = 1
  apply_immediately  = true

  # Floci emula el plano de control con un subconjunto de campos. Se ignoran
  # los valores que el provider normaliza para evitar diffs permanentes.
  lifecycle {
    ignore_changes = [
      apply_immediately,
      at_rest_encryption_enabled,
      auto_minor_version_upgrade,
      automatic_failover_enabled,
      engine_version,
      final_snapshot_identifier,
      kms_key_id,
      log_delivery_configuration,
      maintenance_window,
      multi_az_enabled,
      notification_topic_arn,
      parameter_group_name,
      preferred_cache_cluster_azs,
      security_group_ids,
      snapshot_retention_limit,
      snapshot_window,
      subnet_group_name,
      transit_encryption_enabled,
      user_group_ids,
    ]
  }
}
