CREATE TABLE IF NOT EXISTS media_classification_settings (
    singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    settings JSONB NOT NULL CHECK (jsonb_typeof(settings) = 'object'),
    revision BIGINT NOT NULL DEFAULT 1 CHECK (revision > 0)
);

COMMENT ON TABLE media_classification_settings IS
    'Opt-in shared Config v5 presentation preferences. Contains no media or artwork coordination state.';
