-- Synthetic reduced ConTrack schema for end-to-end restore/mapping verification.
CREATE TABLE project(project_id text PRIMARY KEY, project_name text NOT NULL);
CREATE TABLE demo_sequence_check(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,value text);
INSERT INTO demo_sequence_check(value) VALUES ('preserve identity ownership');
CREATE TABLE branch(project_id text REFERENCES project, branch_uuid text, branch_name text, removed boolean,
 PRIMARY KEY(project_id,branch_uuid));
CREATE TABLE repository_setting(project_id text REFERENCES project, repository_uuid text, repository text,
 repository_uri text, repo_name text, removed boolean, PRIMARY KEY(project_id,repository_uuid));
CREATE TABLE branch_in_repository(project_id text, branch_uuid text, repository_uuid text,
 branch_in_repository_uuid text, branch_in_reporitory_path text, base_revision text,
 PRIMARY KEY(project_id,branch_uuid,repository_uuid,branch_in_repository_uuid));
CREATE TABLE file(project_id text, branch_uuid text, file_uuid text, repository_uuid text,
 repository_path text, revision bigint, file_hash text, hash_commit text, created_at timestamp,
 updated_at timestamp, changed_by_repository boolean, PRIMARY KEY(project_id,branch_uuid,file_uuid));
CREATE TABLE product(project_id text, branch_uuid text, product_uuid text, file_uuid text, name text,
 xml text, file_hash text, PRIMARY KEY(project_id,branch_uuid,product_uuid));
CREATE TABLE tree(project_id text, branch_uuid text, tree_uuid text, domain_uuid text, product_uuid text,
 file_uuid text, repository_uuid text, tree_path text, tag_uuid text,
 PRIMARY KEY(project_id,branch_uuid,domain_uuid,tree_uuid));
CREATE TABLE user_tag(project_id text, branch_uuid text, repository_uuid text, user_id text, tag_uuid text);
INSERT INTO project VALUES ('p1','Masked project'),('p2','Other project');
INSERT INTO branch VALUES ('p1','b1','Demo',false),('p2','b2','Other',false);
INSERT INTO repository_setting VALUES ('p1','r1','Subversion','svn://customer.invalid/repo','Masked repo',false),
 ('p2','r2','Subversion','svn://customer.invalid/other','Other repo',false);
INSERT INTO branch_in_repository VALUES ('p1','b1','r1','binding1','branches/demo','12345'),
 ('p2','b2','r2','binding2','trunk','99');
INSERT INTO file VALUES ('p1','b1','f1','r1','documents/仕様 @ demo.xlsx',12345,'old-repo-hash',NULL,NULL,'2020-01-02',false),
 ('p1','b1','f2','r1','documents/readme.txt',12345,'old-repo-hash',NULL,'2019-01-01','2020-01-02',false),
 ('p2','b2','f3','r2','other.txt',99,NULL,NULL,NULL,NULL,false);
INSERT INTO product VALUES ('p1','b1','product1','f1','Sheet A','KEEP_XML_A','KEEP_HASH_A'),
 ('p1','b1','product2','f1','Sheet B','KEEP_XML_B','KEEP_HASH_B'),
 ('p1','b1','product3','f2','Readme','KEEP_XML_C','KEEP_HASH_C');
INSERT INTO tree VALUES ('p1','b1','tree1','domain1','product1','f1','r1','/Logical/Sheet A',NULL),
 ('p1','b1','tree2','domain1','product2','f1','r1','/Logical/Sheet B',NULL),
 ('p1','b1','tree3','domain1','product3','f2','r1','/Readme',NULL);
