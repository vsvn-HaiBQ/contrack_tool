-- Compact regression DDL: verifies ownership/key generation, not production business defaults.
INSERT INTO project(project_id,project_name) VALUES('p1','Seed project');
INSERT INTO branch VALUES('p1','b1','Seed branch',false);
INSERT INTO repository_setting VALUES('p1','r1','Seed repository',false,NULL);
INSERT INTO file VALUES('p1','b1','f1','r1','Seed');
INSERT INTO product VALUES('p1','b1','pd1','Seed product','f1');
CREATE TABLE analysis_task(project_id text,branch_uuid varchar(36),analysis_task_id varchar(36),file_uuid varchar(36),
 PRIMARY KEY(project_id,branch_uuid,analysis_task_id,file_uuid));
CREATE TABLE diffs_analysis_result(project_id text,branch_uuid varchar(36),analysis_task_id varchar(36),file_uuid varchar(36),element_uuid varchar(36),
 PRIMARY KEY(project_id,branch_uuid,analysis_task_id,file_uuid,element_uuid));
CREATE TABLE element_analysis_result(LIKE diffs_analysis_result INCLUDING ALL);
CREATE TABLE attribute_evidence_setting(project_id text,branch_uuid varchar(36),evidence_attribute_uuid varchar(36),
 PRIMARY KEY(project_id,branch_uuid,evidence_attribute_uuid));
CREATE TABLE attribute_evidence_enum(project_id text,branch_uuid varchar(36),evidence_attribute_uuid varchar(36),attribute_evidence_setting_uuid varchar(36),
 PRIMARY KEY(project_id,branch_uuid,evidence_attribute_uuid,attribute_evidence_setting_uuid));
CREATE TABLE fmea_set(fmea_set_uuid varchar(36),project_id text,branch_uuid varchar(36),name text NOT NULL,
 PRIMARY KEY(fmea_set_uuid,project_id,branch_uuid));
CREATE TABLE fmea(fmea_uuid varchar(36),fmea_set_uuid varchar(36),project_id text,branch_uuid varchar(36),product_uuid varchar(36),fmea_type integer,seq integer,
 PRIMARY KEY(fmea_uuid,fmea_set_uuid,project_id,branch_uuid,product_uuid,fmea_type,seq));
CREATE TABLE fmea_vendor(project_id text,branch_uuid varchar(36),vendor_uuid varchar(36),PRIMARY KEY(project_id,branch_uuid,vendor_uuid));
CREATE TABLE fmea_action_priority(action_priority_uuid varchar(36),vendor_uuid varchar(36),project_id text,branch_uuid varchar(36),
 PRIMARY KEY(action_priority_uuid,vendor_uuid,project_id,branch_uuid));
CREATE TABLE fmea_display_column(fmea_display_column_uuid varchar(36),project_id text,branch_uuid varchar(36),PRIMARY KEY(fmea_display_column_uuid,project_id,branch_uuid));
CREATE TABLE fmea_display_column_detail(fmea_display_column_uuid varchar(36),fmea_display_column_detail_uuid varchar(36),project_id text,branch_uuid varchar(36),
 PRIMARY KEY(fmea_display_column_uuid,fmea_display_column_detail_uuid,project_id,branch_uuid));
CREATE TABLE fmea_guideword(guide_word_uuid varchar(36),project_id text,branch_uuid varchar(36),PRIMARY KEY(guide_word_uuid,project_id,branch_uuid));
CREATE TABLE fmea_failure_mode(failure_mode_uuid varchar(36),guide_word_uuid varchar(36),project_id text,branch_uuid varchar(36),PRIMARY KEY(failure_mode_uuid,guide_word_uuid,project_id,branch_uuid));
CREATE TABLE fmea_rating(fmea_rating_uuid varchar(36),project_id text,branch_uuid varchar(36),PRIMARY KEY(fmea_rating_uuid,project_id,branch_uuid));
CREATE TABLE fmea_rating_involuntary(project_id text,branch_uuid varchar(36),fmea_rating_uuid varchar(36),vendor_uuid varchar(36),PRIMARY KEY(project_id,branch_uuid,fmea_rating_uuid,vendor_uuid));
CREATE TABLE branch_in_repository(project_id text,branch_uuid varchar(36),repository_uuid varchar(36),branch_in_repository_uuid varchar(36),
 tag_uuid varchar(36) NOT NULL DEFAULT '',is_branch_tag boolean NOT NULL DEFAULT false,
 PRIMARY KEY(project_id,branch_uuid,repository_uuid,branch_in_repository_uuid));
CREATE TABLE tag(project_id text,branch_uuid varchar(36),repository_uuid varchar(36),branch_in_repository_uuid varchar(36),tag_uuid varchar(36),
 PRIMARY KEY(project_id,branch_uuid,repository_uuid,branch_in_repository_uuid,tag_uuid));
