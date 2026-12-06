CREATE TABLE rework_orders (
    id uuid PRIMARY KEY,
    order_no text NOT NULL UNIQUE,
    label text NOT NULL,
    opened_at timestamptz NOT NULL,
    completed_at timestamptz,
    actual_hours numeric(12,3),
    late_recorded boolean NOT NULL DEFAULT false,
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (completed_at IS NULL OR completed_at >= opened_at),
    CHECK (actual_hours IS NULL OR actual_hours >= 0)
);
CREATE INDEX rework_orders_opened ON rework_orders (opened_at);

CREATE TABLE pressing_slots (
    id uuid PRIMARY KEY,
    starts_at timestamptz NOT NULL UNIQUE,
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open','confirmed')),
    reel_label text,
    plan jsonb,
    decided_at timestamptz,
    confirmed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((state='confirmed') = (reel_label IS NOT NULL AND confirmed_at IS NOT NULL))
);

-- One slot holds exactly one reel: the primary key makes a second concurrent
-- confirmation impossible even when two schedulers submit at the same instant.
CREATE TABLE slot_bookings (
    slot_id uuid PRIMARY KEY REFERENCES pressing_slots(id) ON DELETE CASCADE,
    reel_label text NOT NULL,
    order_id uuid REFERENCES rework_orders(id),
    confirmed_by uuid REFERENCES users(id),
    confirmed_at timestamptz NOT NULL DEFAULT now()
);
