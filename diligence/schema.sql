CREATE TABLE IF NOT EXISTS excerpts (
    snapshot text NOT NULL, id text NOT NULL, accession text NOT NULL,
    section text NOT NULL, location text NOT NULL, body text NOT NULL, url text NOT NULL,
    PRIMARY KEY (snapshot,id)
);
CREATE TABLE IF NOT EXISTS facts (
    snapshot text NOT NULL, id text NOT NULL, source_id text NOT NULL,
    value numeric NOT NULL, unit text NOT NULL, statement text NOT NULL,
    period_start date, period_end date NOT NULL, provenance jsonb NOT NULL,
    PRIMARY KEY (snapshot,id),
    FOREIGN KEY (snapshot,source_id) REFERENCES excerpts(snapshot,id)
);
CREATE TABLE IF NOT EXISTS runs (
    id uuid PRIMARY KEY, snapshot text NOT NULL, owner text NOT NULL, client_hash text NOT NULL,
    question text NOT NULL, status text NOT NULL CHECK (status IN
        ('queued','running','succeeded','failed','insufficient_evidence')),
    created_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz, finished_at timestamptz,
    lease_until timestamptz, attempt integer NOT NULL DEFAULT 0, error text,
    transcript jsonb NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS runs_queue ON runs(status, created_at);
CREATE TABLE IF NOT EXISTS reports (
    run_id uuid PRIMARY KEY REFERENCES runs(id), snapshot text NOT NULL,
    brief jsonb NOT NULL, evidence jsonb NOT NULL, calculations jsonb NOT NULL,
    model text NOT NULL, prompt_version text NOT NULL
);
