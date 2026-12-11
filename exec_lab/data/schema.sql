-- exec_lab 人造迷你样本库：为每张表建全量列，配一份最小合成数据集。
-- dt 用 VARCHAR 而非 DATE，保留 Hive 字符串比较语义（日期格式错即漏纳/误纳）。
CREATE SCHEMA IF NOT EXISTS final_szlm;

CREATE TABLE IF NOT EXISTS final_szlm.dwd_device_history_track_di (
  did VARCHAR,
  lat DOUBLE,
  lon DOUBLE,
  ts TIMESTAMP,
  accuracy DOUBLE,
  type VARCHAR,
  ip VARCHAR,
  aoi_id BIGINT,
  country VARCHAR,
  province VARCHAR,
  city VARCHAR,
  dt VARCHAR,
  ip_accuracy VARCHAR
);

CREATE TABLE IF NOT EXISTS final_szlm.dwd_szlm_did_ip_di (
  did VARCHAR,
  ip VARCHAR,
  scene VARCHAR,
  time_period VARCHAR,
  active_cnt BIGINT,
  update_time VARCHAR,
  dt VARCHAR
);

CREATE TABLE IF NOT EXISTS final_szlm.dim_cell_info (
  channel_number BIGINT,
  ci BIGINT,
  lac BIGINT,
  lat DOUBLE,
  lon DOUBLE,
  mcc VARCHAR,
  mnc VARCHAR,
  nci BIGINT,
  network_type VARCHAR,
  pci BIGINT,
  radius BIGINT,
  tac DOUBLE,
  update_time VARCHAR
);

CREATE TABLE IF NOT EXISTS final_szlm.dim_did_info_kudu (
  did VARCHAR,
  device_vendor VARCHAR,
  device_model VARCHAR,
  device_manufacturer VARCHAR,
  os VARCHAR,
  idfa VARCHAR,
  mac VARCHAR,
  oaid VARCHAR,
  google_ads_id BIGINT,
  imei1 VARCHAR,
  imei2 VARCHAR,
  imsi1 VARCHAR,
  imsi2 VARCHAR,
  id BIGINT,
  update_time VARCHAR,
  os_version VARCHAR
);

CREATE TABLE IF NOT EXISTS final_szlm.dim_app_id_info (
  id BIGINT,
  p_apk VARCHAR,
  p_name VARCHAR,
  install_users BIGINT,
  install_ratio DOUBLE,
  update_time VARCHAR,
  show_name VARCHAR,
  category VARCHAR,
  sec_category VARCHAR,
  developer VARCHAR,
  country VARCHAR,
  flag VARCHAR,
  category_update_time VARCHAR,
  day VARCHAR
);

CREATE TABLE IF NOT EXISTS final_szlm.dwd_device_app_all (
  did VARCHAR,
  id INT,
  first_install_time BIGINT,
  last_install_time BIGINT,
  app_version VARCHAR,
  update_dt VARCHAR
);
