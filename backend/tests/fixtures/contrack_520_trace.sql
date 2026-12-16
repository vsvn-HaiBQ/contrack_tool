-- Reduced regression fixture, not production DDL. No physical business FKs:
-- these links must be supplied and verified by the source sampling policies.
ALTER TABLE contrack_user ADD UNIQUE(user_id);
CREATE TABLE product_domain(project_id text,product_domain_uuid varchar(36),product_domain_name text NOT NULL,
 PRIMARY KEY(project_id,product_domain_uuid));
CREATE TABLE auto_trace_destination_setting(project_id text,branch_uuid varchar(36),domain_uuid varchar(36),
 trace_destination_setting_seq integer,PRIMARY KEY(project_id,branch_uuid,domain_uuid,trace_destination_setting_seq));
CREATE TABLE auto_trace_element_id_setting(project_id text,branch_uuid varchar(36),domain_uuid varchar(36),
 seq integer,PRIMARY KEY(project_id,branch_uuid,domain_uuid,seq));
CREATE TABLE file_flag_edit(project_id text,branch_uuid varchar(36),file_uuid varchar(36) UNIQUE,
 user_id text,action integer CHECK(action IN(1,2)),updated_at timestamp NOT NULL,
 PRIMARY KEY(project_id,branch_uuid,file_uuid,user_id,action));
CREATE TABLE in_process_trace(project_id text,branch_uuid varchar(36),upper_product_uuid varchar(36),
 upper_element_uuid varchar(36),lower_product_uuid varchar(36),lower_element_uuid varchar(36),
 PRIMARY KEY(project_id,branch_uuid,upper_product_uuid,upper_element_uuid,lower_product_uuid,lower_element_uuid));
CREATE TABLE inter_process_trace(LIKE in_process_trace INCLUDING ALL);
CREATE TABLE in_process_trace_status(LIKE in_process_trace INCLUDING ALL);
CREATE TABLE inter_process_trace_status(LIKE in_process_trace INCLUDING ALL);
-- Unrelated empty features with contained keys must never become mandatory parents.
CREATE TABLE trace_line_type_llm(project_id text,branch_uuid varchar(36),PRIMARY KEY(project_id,branch_uuid));
CREATE TABLE attribute_datatype(project_id text,branch_uuid varchar(36),attribute_uuid varchar(36),
 PRIMARY KEY(project_id,branch_uuid,attribute_uuid));
CREATE TABLE tag(project_id text,branch_uuid varchar(36),repository_uuid varchar(36),branch_in_repository_uuid varchar(36),
 tag_uuid varchar(36),PRIMARY KEY(project_id,branch_uuid,repository_uuid,branch_in_repository_uuid,tag_uuid));
CREATE TABLE branch_in_repository(project_id text,branch_uuid varchar(36),branch_in_repository_uuid varchar(36),
 repository_uuid varchar(36) NOT NULL,tag_uuid varchar(36),
 PRIMARY KEY(project_id,branch_uuid,repository_uuid,branch_in_repository_uuid),
 FOREIGN KEY(project_id,branch_uuid,repository_uuid,branch_in_repository_uuid,tag_uuid)
 REFERENCES tag(project_id,branch_uuid,repository_uuid,branch_in_repository_uuid,tag_uuid));
