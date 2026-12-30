# Data Model: Drop the Unused ACL GIN Indexes

## Chunk table indexes (created with the table)

| Index | Created before | After |
|---|---|---|
| `{t}_document_id_idx` on `(document_id)` | yes | yes |
| `{t}_acl_users_idx` GIN on `acl_users` | yes | **removed** |
| `{t}_acl_groups_idx` GIN on `acl_groups` | yes | **removed** |
| `{t}_embedding_hnsw_idx` HNSW on `embedding` | yes | yes |
| `{t}_tsv_idx` GIN on `tsv` (keyword search on) | yes | yes |

## Startup index check (`_check_existing_table`)

| Expected index | Before | After |
|---|---|---|
| `{t}_document_id_idx` | warned if missing | warned if missing |
| `{t}_acl_users_idx` | warned if missing | **not checked** |
| `{t}_acl_groups_idx` | warned if missing | **not checked** |
| `{t}_embedding_hnsw_idx` | warned if missing | warned if missing |
| `{t}_tsv_idx` (when `tsv` exists) | warned if missing | warned if missing |

## Unchanged

- Table columns, `acl_public` / `acl_users` / `acl_groups` values, the upsert statement.
- The permission predicate `_ACL_CLAUSE` used by vector and keyword search.
- `_MAX_TABLE_NAME_BYTES` (40): a conservative limit derived from the longest derived
  name; left as is.
