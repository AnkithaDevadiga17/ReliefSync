-- ReliefSync migration 001 - Phase 2: volunteer shelter occupancy reporting.
-- Additive only: no existing column, table or row is dropped or rewritten.
-- Works on MariaDB 10.4+ (XAMPP) and MySQL 5.7+/8. Run with: python migrate.py

-- 1. Volunteer assignments can now point at an affected area and a shelter,
--    and carry a reporting shift. Old rows keep NULL / 'general'.
ALTER TABLE volunteer_assignments
  ADD COLUMN area_id INT(11) NULL AFTER disaster_id,
  ADD COLUMN shelter_id INT(11) NULL AFTER area_id,
  ADD COLUMN assignment_type VARCHAR(30) NOT NULL DEFAULT 'general' AFTER assigned_role,
  ADD COLUMN reporting_shift ENUM('morning','afternoon','evening','night','any') NULL AFTER shelter_id,
  ADD KEY idx_assignment_shelter (shelter_id, assignment_status),
  ADD CONSTRAINT fk_assignment_area FOREIGN KEY (area_id) REFERENCES locations (location_id),
  ADD CONSTRAINT fk_assignment_shelter FOREIGN KEY (shelter_id) REFERENCES shelters (shelter_id);

-- 2. Shelters remember where the official occupancy number came from, so a
--    manually typed number is never shown as a verified field report.
ALTER TABLE shelters
  ADD COLUMN occupancy_source ENUM('manual','volunteer_report') NOT NULL DEFAULT 'manual',
  ADD COLUMN occupancy_verified_at DATETIME NULL,
  ADD COLUMN occupancy_report_id INT(11) NULL;

-- 3. Occupancy reports: one row per submission, never overwritten (history).
--    primary_slot is 1 while a report is pending or verified and NULL once it
--    is rejected. The unique key below therefore allows only ONE live report
--    per shelter, date and shift, and frees the slot again after a rejection.
CREATE TABLE shelter_occupancy_reports (
  report_id INT(11) NOT NULL AUTO_INCREMENT,
  assignment_id INT(11) NOT NULL,
  volunteer_id INT(11) NOT NULL,
  shelter_id INT(11) NOT NULL,
  disaster_id INT(11) NOT NULL,
  area_id INT(11) NOT NULL,
  report_date DATE NOT NULL,
  reporting_shift ENUM('morning','afternoon','evening','night') NOT NULL,
  current_occupancy INT(11) NOT NULL,
  new_arrivals INT(11) NOT NULL DEFAULT 0,
  departures INT(11) NOT NULL DEFAULT 0,
  remarks VARCHAR(500) DEFAULT NULL,
  previous_occupancy INT(11) DEFAULT NULL,
  status ENUM('pending','verified','rejected') NOT NULL DEFAULT 'pending',
  primary_slot TINYINT(1) GENERATED ALWAYS AS (CASE WHEN status IN ('pending','verified') THEN 1 ELSE NULL END) STORED,
  submitted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  reviewed_by INT(11) DEFAULT NULL,
  reviewed_at DATETIME DEFAULT NULL,
  review_remarks VARCHAR(500) DEFAULT NULL,
  official_before INT(11) DEFAULT NULL,
  official_after INT(11) DEFAULT NULL,
  PRIMARY KEY (report_id),
  UNIQUE KEY uq_occupancy_live_report (shelter_id, report_date, reporting_shift, primary_slot),
  KEY idx_occupancy_status (status, submitted_at),
  KEY idx_occupancy_area (disaster_id, area_id),
  KEY idx_occupancy_volunteer (volunteer_id, submitted_at),
  CONSTRAINT fk_occupancy_assignment FOREIGN KEY (assignment_id) REFERENCES volunteer_assignments (assignment_id),
  CONSTRAINT fk_occupancy_volunteer FOREIGN KEY (volunteer_id) REFERENCES volunteers (volunteer_id),
  CONSTRAINT fk_occupancy_shelter FOREIGN KEY (shelter_id) REFERENCES shelters (shelter_id),
  CONSTRAINT fk_occupancy_disaster FOREIGN KEY (disaster_id) REFERENCES disasters (disaster_id),
  CONSTRAINT fk_occupancy_area FOREIGN KEY (area_id) REFERENCES locations (location_id),
  CONSTRAINT fk_occupancy_reviewer FOREIGN KEY (reviewed_by) REFERENCES users (user_id),
  CONSTRAINT chk_occupancy_numbers CHECK (current_occupancy >= 0 AND new_arrivals >= 0 AND departures >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- 4. Audit trail for every status change of a report.
CREATE TABLE shelter_occupancy_audit (
  audit_id INT(11) NOT NULL AUTO_INCREMENT,
  report_id INT(11) NOT NULL,
  shelter_id INT(11) NOT NULL,
  disaster_id INT(11) NOT NULL,
  area_id INT(11) NOT NULL,
  user_id INT(11) DEFAULT NULL,
  action VARCHAR(30) NOT NULL,
  from_status VARCHAR(20) DEFAULT NULL,
  to_status VARCHAR(20) NOT NULL,
  remarks VARCHAR(500) DEFAULT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (audit_id),
  KEY idx_occupancy_audit_report (report_id),
  CONSTRAINT fk_occupancy_audit_report FOREIGN KEY (report_id) REFERENCES shelter_occupancy_reports (report_id),
  CONSTRAINT fk_occupancy_audit_user FOREIGN KEY (user_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
