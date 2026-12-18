-- Apply once to the existing ReliefSync database. This migration is additive:
-- it preserves current volunteers and notifications without changing their
-- status or removing any records.

ALTER TABLE volunteers
    ADD COLUMN address VARCHAR(500) NULL AFTER phone,
    ADD COLUMN verification_status ENUM(
        'Pending',
        'Processing',
        'Checks Passed',
        'Flagged for Review',
        'Approved',
        'Rejected'
    ) NOT NULL DEFAULT 'Approved' AFTER availability,
    ADD KEY idx_volunteers_verification_status (verification_status),
    ADD KEY idx_volunteers_location_status (location_id, verification_status);

ALTER TABLE notifications
    ADD COLUMN recipient_user_id INT(11) NULL AFTER notification_id,
    ADD KEY idx_notifications_recipient_read_created (
        recipient_user_id,
        is_read,
        created_at
    ),
    ADD CONSTRAINT fk_notification_recipient
        FOREIGN KEY (recipient_user_id)
        REFERENCES users (user_id)
        ON DELETE CASCADE;

CREATE TABLE volunteer_identity_documents (
    document_id INT(11) NOT NULL AUTO_INCREMENT,
    volunteer_id INT(11) NOT NULL,
    storage_key CHAR(36) NOT NULL,
    original_filename VARCHAR(255) NOT NULL,
    mime_type VARCHAR(40) NOT NULL,
    file_size INT(11) NOT NULL,
    fingerprint CHAR(64) NOT NULL,
    ocr_status ENUM('processing', 'completed', 'failed')
        NOT NULL DEFAULT 'processing',
    extracted_name VARCHAR(120) DEFAULT NULL,
    readability ENUM('readable', 'unreadable', 'unknown')
        NOT NULL DEFAULT 'unknown',
    name_match ENUM('matched', 'mismatch', 'unavailable')
        NOT NULL DEFAULT 'unavailable',
    duplicate_document TINYINT(1) NOT NULL DEFAULT 0,
    verification_flags TEXT DEFAULT NULL,
    is_current TINYINT(1) NOT NULL DEFAULT 1,
    submitted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewer_id INT(11) DEFAULT NULL,
    reviewer_remarks VARCHAR(1000) DEFAULT NULL,
    reviewed_at DATETIME DEFAULT NULL,
    PRIMARY KEY (document_id),
    UNIQUE KEY uq_volunteer_document_storage_key (storage_key),
    KEY idx_volunteer_document_fingerprint (fingerprint),
    KEY idx_volunteer_document_current (volunteer_id, is_current),
    KEY idx_volunteer_document_reviewer (reviewer_id),
    CONSTRAINT fk_volunteer_document_profile
        FOREIGN KEY (volunteer_id)
        REFERENCES volunteers (volunteer_id)
        ON DELETE CASCADE,
    CONSTRAINT fk_volunteer_document_reviewer
        FOREIGN KEY (reviewer_id)
        REFERENCES users (user_id)
        ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE volunteer_verification_audit (
    audit_id INT(11) NOT NULL AUTO_INCREMENT,
    volunteer_id INT(11) NOT NULL,
    document_id INT(11) DEFAULT NULL,
    reviewer_id INT(11) DEFAULT NULL,
    action VARCHAR(40) NOT NULL,
    from_status VARCHAR(40) NOT NULL,
    to_status VARCHAR(40) NOT NULL,
    remarks VARCHAR(1000) DEFAULT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (audit_id),
    KEY idx_volunteer_audit_history (volunteer_id, created_at),
    KEY idx_volunteer_audit_reviewer (reviewer_id),
    CONSTRAINT fk_volunteer_audit_profile
        FOREIGN KEY (volunteer_id)
        REFERENCES volunteers (volunteer_id)
        ON DELETE CASCADE,
    CONSTRAINT fk_volunteer_audit_document
        FOREIGN KEY (document_id)
        REFERENCES volunteer_identity_documents (document_id)
        ON DELETE SET NULL,
    CONSTRAINT fk_volunteer_audit_reviewer
        FOREIGN KEY (reviewer_id)
        REFERENCES users (user_id)
        ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
