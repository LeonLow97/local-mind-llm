CREATE TABLE message_sources (
    message_id UUID PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    sources JSONB NOT NULL CHECK (jsonb_typeof(sources) = 'array')
);
