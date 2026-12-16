-- Reduced verification fixture based on the supplied key/column model.
-- Not production DDL: physical types below are test choices, not claimed live-DB facts.
-- Deliberately no business FOREIGN KEY constraints: sampling reference checks must work without them.
CREATE TABLE project(project_seq_no bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 project_id text NOT NULL UNIQUE,project_name varchar(100) NOT NULL UNIQUE);
CREATE TABLE contrack_user(user_seq_no bigint PRIMARY KEY,user_id text NOT NULL,password_hash text NOT NULL);
CREATE TABLE user_role(user_role_seq_no bigint PRIMARY KEY,name text NOT NULL);
CREATE TABLE branch(project_id text,branch_uuid varchar(36),branch_name varchar(80),removed boolean,
 PRIMARY KEY(project_id,branch_uuid));
CREATE TABLE repository_setting(project_id text,repository_uuid varchar(36),repo_name varchar(80),removed boolean,
 repository_uri text,PRIMARY KEY(project_id,repository_uuid));
CREATE TABLE project_member(project_id text,user_seq_no bigint,user_role_seq_no bigint NOT NULL,
 PRIMARY KEY(project_id,user_seq_no));
CREATE TABLE file(project_id text,branch_uuid varchar(36),file_uuid varchar(36),repository_uuid varchar(36) NOT NULL,
 author varchar(8) NOT NULL,PRIMARY KEY(project_id,branch_uuid,file_uuid));
CREATE TABLE product(project_id text,branch_uuid varchar(36),product_uuid varchar(36),name varchar(80) NOT NULL,
 file_uuid varchar(36) NOT NULL,PRIMARY KEY(project_id,branch_uuid,product_uuid));
CREATE TABLE element(project_id text,branch_uuid varchar(36),product_uuid varchar(36),element_uuid varchar(36),
 name varchar(80) NOT NULL,"index" integer NOT NULL,PRIMARY KEY(project_id,branch_uuid,product_uuid,element_uuid));
CREATE TABLE attribute_setting(project_id text,branch_uuid varchar(36),attribute_uuid varchar(36),attribute_name varchar(80),
 PRIMARY KEY(project_id,branch_uuid,attribute_uuid));
CREATE TABLE attribute(project_id text,branch_uuid varchar(36),product_uuid varchar(36),element_uuid varchar(36),
 attribute_uuid varchar(36),value varchar(8) NOT NULL,created_at timestamp NOT NULL,
 PRIMARY KEY(project_id,branch_uuid,product_uuid,element_uuid,attribute_uuid));
INSERT INTO contrack_user VALUES(1,'existing-user','UNCHANGED_HASH');
INSERT INTO user_role VALUES(1,'existing-role');
