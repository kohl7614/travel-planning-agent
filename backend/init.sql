CREATE TABLE IF NOT EXISTS users (
    id            UUID NOT NULL,
    username      VARCHAR(50),
    email         VARCHAR(100),
    password_hash VARCHAR(255),
    preferences   JSON,
    created_at    TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at    TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_users_username ON users (username);
CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users (email);
CREATE TABLE IF NOT EXISTS conversation (
    id          UUID NOT NULL,
    user_id     UUID NOT NULL,
    title       VARCHAR(200) NOT NULL,
    status      VARCHAR(20) NOT NULL,
    extra_info  JSON NOT NULL,
    created_at  TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at  TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_conversation_user_id ON conversation (user_id);
CREATE INDEX IF NOT EXISTS ix_conversation_status ON conversation (status);
CREATE TABLE IF NOT EXISTS itinerary_plans (
    plan_id         VARCHAR(36) NOT NULL,
    conversation_id UUID NOT NULL,
    plan_data       JSON NOT NULL,
    status          INTEGER NOT NULL,
    created_at      TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (plan_id),
    FOREIGN KEY (conversation_id) REFERENCES conversation (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_itinerary_plans_conversation_id ON itinerary_plans (conversation_id);
CREATE INDEX IF NOT EXISTS ix_itinerary_plans_plan_id ON itinerary_plans (plan_id);
CREATE TABLE IF NOT EXISTS message (
    id              UUID NOT NULL,
    conversation_id UUID NOT NULL,
    role            VARCHAR(20) NOT NULL,
    content         TEXT NOT NULL,
    extra_info      JSON NOT NULL,
    created_at      TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY (conversation_id) REFERENCES conversation (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_message_conversation_id ON message (conversation_id);
CREATE INDEX IF NOT EXISTS ix_message_role ON message (role);
CREATE INDEX IF NOT EXISTS ix_message_created_at ON message (created_at);
