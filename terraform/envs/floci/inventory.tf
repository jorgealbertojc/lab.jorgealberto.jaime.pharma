# ------------------------------------------------------------
# Inventario en DynamoDB
#
# Clave compuesta codigo + lote para conservar varios lotes del
# mismo producto. GSIs para buscar por producto y categoría.
# ------------------------------------------------------------
resource "aws_dynamodb_table" "inventory" {
  name         = var.inventory_table
  billing_mode = "PAY_PER_REQUEST"

  hash_key  = "codigo"
  range_key = "lote"

  attribute {
    name = "codigo"
    type = "S"
  }

  attribute {
    name = "lote"
    type = "S"
  }

  attribute {
    name = "producto"
    type = "S"
  }

  attribute {
    name = "categoria"
    type = "S"
  }

  global_secondary_index {
    name            = "producto-index"
    hash_key        = "producto"
    projection_type = "ALL"
  }

  global_secondary_index {
    name            = "categoria-index"
    hash_key        = "categoria"
    projection_type = "ALL"
  }
}
