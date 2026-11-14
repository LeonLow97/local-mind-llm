-- Validate adopted schemas without changing the checksum of migration 0001.
-- Any mismatch stops startup before the application can use an invalid schema.
DO $validation$
DECLARE
    mismatch TEXT;
BEGIN
    WITH expected(table_name, column_name, type_name, default_expression) AS (
        VALUES
            ('conversations', 'id', 'uuid', NULL),
            ('conversations', 'title', 'character varying(120)', NULL),
            ('conversations', 'created_at', 'timestamp with time zone', 'now()'),
            ('conversations', 'updated_at', 'timestamp with time zone', 'now()'),
            ('messages', 'id', 'uuid', NULL),
            ('messages', 'conversation_id', 'uuid', NULL),
            ('messages', 'role', 'character varying(10)', NULL),
            ('messages', 'content', 'text', NULL),
            ('messages', 'created_at', 'timestamp with time zone', 'now()')
    ), actual AS (
        SELECT
            relation.relname::TEXT AS table_name,
            attribute.attname::TEXT AS column_name,
            format_type(attribute.atttypid, attribute.atttypmod) AS type_name,
            attribute.attnotnull AS not_null,
            attribute.attgenerated AS generated,
            attribute.attidentity AS identity,
            pg_get_expr(default_value.adbin, default_value.adrelid) AS default_expression
        FROM pg_attribute AS attribute
        JOIN pg_class AS relation ON relation.oid = attribute.attrelid
        LEFT JOIN pg_attrdef AS default_value
            ON default_value.adrelid = attribute.attrelid
            AND default_value.adnum = attribute.attnum
        WHERE attribute.attrelid IN (to_regclass('conversations'), to_regclass('messages'))
            AND attribute.attnum > 0 AND NOT attribute.attisdropped
    )
    SELECT format('%s.%s', coalesce(expected.table_name, actual.table_name),
        coalesce(expected.column_name, actual.column_name))
    INTO mismatch
    FROM expected FULL JOIN actual USING (table_name, column_name)
    WHERE expected.table_name IS NULL OR actual.table_name IS NULL
        OR actual.type_name IS DISTINCT FROM expected.type_name
        OR NOT actual.not_null
        OR actual.generated <> '' OR actual.identity <> ''
        OR actual.default_expression IS DISTINCT FROM expected.default_expression
    LIMIT 1;

    IF mismatch IS NOT NULL THEN
        RAISE EXCEPTION 'Incompatible conversation schema: column %', mismatch
            USING ERRCODE = '23514';
    END IF;

    WITH expected(table_name, definition) AS (
        VALUES
            ('conversations', 'PRIMARY KEY (id)'),
            ('messages', 'PRIMARY KEY (id)'),
            ('messages', 'FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE'),
            ('messages', $constraint$CHECK (((role)::text = ANY ((ARRAY['user'::character varying, 'assistant'::character varying])::text[])))$constraint$)
    ), actual AS (
        SELECT
            CASE WHEN conrelid = to_regclass('conversations')
                THEN 'conversations' ELSE 'messages' END AS table_name,
            pg_get_constraintdef(oid) AS definition,
            convalidated AS validated
        FROM pg_constraint
        WHERE conrelid IN (to_regclass('conversations'), to_regclass('messages'))
            AND contype IN ('p', 'f', 'c', 'u', 'x')
    )
    SELECT format('%s: %s', coalesce(expected.table_name, actual.table_name),
        coalesce(expected.definition, actual.definition))
    INTO mismatch
    FROM expected FULL JOIN actual USING (table_name, definition)
    WHERE expected.table_name IS NULL OR actual.table_name IS NULL OR NOT actual.validated
    LIMIT 1;

    IF mismatch IS NOT NULL THEN
        RAISE EXCEPTION 'Incompatible conversation schema: constraint %', mismatch
            USING ERRCODE = '23514';
    END IF;

    WITH expected(table_name, index_name, columns) AS (
        VALUES
            ('conversations', 'ix_conversations_updated_at', 'updated_at DESC, id'),
            ('messages', 'ix_messages_conversation_created_at', 'conversation_id, created_at, id')
    )
    SELECT expected.index_name INTO mismatch
    FROM expected
    JOIN pg_class AS relation ON relation.oid = to_regclass(expected.table_name)
    JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace
    LEFT JOIN pg_class AS index_relation
        ON index_relation.relnamespace = relation.relnamespace
        AND index_relation.relname = expected.index_name
    LEFT JOIN pg_index AS index_info
        ON index_info.indexrelid = index_relation.oid AND index_info.indrelid = relation.oid
    WHERE NOT coalesce(index_info.indisvalid AND index_info.indisready, false)
        OR pg_get_indexdef(index_info.indexrelid) IS DISTINCT FROM format(
            'CREATE INDEX %I ON %I.%I USING btree (%s)',
            expected.index_name, namespace.nspname, expected.table_name, expected.columns
        )
    LIMIT 1;

    IF mismatch IS NOT NULL THEN
        RAISE EXCEPTION 'Incompatible conversation schema: index %', mismatch
            USING ERRCODE = '23514';
    END IF;
END
$validation$;
