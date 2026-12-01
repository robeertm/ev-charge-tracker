BEGIN TRANSACTION;
CREATE TABLE app_config (
	"key" VARCHAR(64) NOT NULL, 
	value TEXT, 
	PRIMARY KEY ("key")
);
INSERT INTO "app_config" VALUES('vehicle_trips_uq_composite_v3_0_109','done');
INSERT INTO "app_config" VALUES('co2_v3_0_65_cleanup','done');
INSERT INTO "app_config" VALUES('co2_v3_0_114_attempt_reset','done');
INSERT INTO "app_config" VALUES('v12v_sentinel_cleanup','done');
INSERT INTO "app_config" VALUES('v3_0_152_stuck_pe_unstick','done');
INSERT INTO "app_config" VALUES('v3_0_153_halt_ohne_dauer','done');
INSERT INTO "app_config" VALUES('v3_0_153_zurueckdatierte_ankunft','done');
INSERT INTO "app_config" VALUES('v3_0_146_pe_gap_replay','done');
INSERT INTO "app_config" VALUES('v3_0_167_obd_zaehler_neu','done');
INSERT INTO "app_config" VALUES('regen_scale_fix_v1','done');
INSERT INTO "app_config" VALUES('regen_scale_fix_v2','done');
INSERT INTO "app_config" VALUES('car_model','Mein Auto');
INSERT INTO "app_config" VALUES('battery_kwh','64.0');
INSERT INTO "app_config" VALUES('battery_soh_baseline','100.0');
INSERT INTO "app_config" VALUES('max_ac_kw','11.0');
INSERT INTO "app_config" VALUES('fossil_co2_per_km','164.0');
INSERT INTO "app_config" VALUES('recuperation_kwh_per_km','0.086');
INSERT INTO "app_config" VALUES('region_settled_v3_0_155','done');
CREATE TABLE charges (
	id INTEGER NOT NULL, 
	vehicle_id INTEGER, 
	date DATE NOT NULL, 
	charge_hour INTEGER, 
	charge_end_hour INTEGER, 
	odometer INTEGER, 
	eur_per_kwh FLOAT, 
	kwh_loaded FLOAT, 
	total_cost FLOAT, 
	charge_type VARCHAR(2), 
	soc_from INTEGER, 
	soc_to INTEGER, 
	soc_charged INTEGER, 
	loss_kwh FLOAT, 
	loss_pct FLOAT, 
	co2_g_per_kwh INTEGER, 
	co2_kg FLOAT, 
	co2_attempts INTEGER, 
	co2_estimated BOOLEAN, 
	notes TEXT, 
	location_lat FLOAT, 
	location_lon FLOAT, 
	location_name VARCHAR(200), 
	operator VARCHAR(64), 
	start_fee_eur FLOAT, 
	blocking_fee_eur FLOAT, 
	needs_review BOOLEAN, 
	wallbox_charge_id INTEGER, 
	created_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(vehicle_id) REFERENCES vehicles (id)
);
INSERT INTO "charges" VALUES(1,1,'2026-09-03',18,20,NULL,0.3,10.0,3.0,'AC',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'typed by hand',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "charges" VALUES(2,1,'2026-09-17',7,7,NULL,0.25,20.0,5.0,'AC',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "charges" VALUES(3,NULL,'2026-09-28',22,23,NULL,0.4,8.5,3.4,'AC',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'legacy row without car',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "charges" VALUES(4,2,'2026-10-05',13,13,NULL,0.0,11.4,0.0,'AC',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'leapmotor-mate:17@1-2 · 13:05–13:52',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "charges" VALUES(5,2,'2026-10-21',19,21,NULL,0.5,30.0,15.0,'AC',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'public DC',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "charges" VALUES(6,1,'2026-11-02',6,8,NULL,0.22,25.0,5.5,'AC',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
CREATE TABLE discarded_readings (
	id INTEGER NOT NULL, 
	device_key VARCHAR(64), 
	source_id VARCHAR(64), 
	end_ts INTEGER, 
	start_ts INTEGER, 
	energy_kwh FLOAT, 
	discarded_at DATETIME, 
	PRIMARY KEY (id)
);
CREATE TABLE geocode_cache (
	id INTEGER NOT NULL, 
	lat_key VARCHAR(20) NOT NULL, 
	lon_key VARCHAR(20) NOT NULL, 
	address TEXT, 
	raw_json TEXT, 
	fetched_at DATETIME, 
	PRIMARY KEY (id)
);
CREATE TABLE maintenance_log (
	id INTEGER NOT NULL, 
	vehicle_id INTEGER, 
	date DATE NOT NULL, 
	item_type VARCHAR(40) NOT NULL, 
	title VARCHAR(120), 
	odometer_km INTEGER, 
	cost_eur FLOAT, 
	notes TEXT, 
	next_due_km INTEGER, 
	next_due_date DATE, 
	created_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(vehicle_id) REFERENCES vehicles (id)
);
CREATE TABLE obd_readings (
	id INTEGER NOT NULL, 
	vehicle_id INTEGER, 
	timestamp DATETIME NOT NULL, 
	source VARCHAR(32), 
	profile VARCHAR(48), 
	soc_bms_pct FLOAT, 
	soc_display_pct FLOAT, 
	soh_pct FLOAT, 
	pack_voltage_v FLOAT, 
	pack_current_a FLOAT, 
	aux_battery_v FLOAT, 
	cell_count INTEGER, 
	cell_min_v FLOAT, 
	cell_max_v FLOAT, 
	cell_avg_v FLOAT, 
	cell_delta_mv FLOAT, 
	temp_min_c FLOAT, 
	temp_max_c FLOAT, 
	temp_avg_c FLOAT, 
	cumulative_charge_ah FLOAT, 
	cumulative_discharge_ah FLOAT, 
	cumulative_charge_kwh FLOAT, 
	cumulative_discharge_kwh FLOAT, 
	odometer_km INTEGER, 
	cell_voltages_json TEXT, 
	cell_temps_json TEXT, 
	raw_json TEXT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(vehicle_id) REFERENCES vehicles (id)
);
CREATE TABLE ocm_cache (
	id INTEGER NOT NULL, 
	lat_key VARCHAR(20) NOT NULL, 
	lon_key VARCHAR(20) NOT NULL, 
	operator VARCHAR(128), 
	title VARCHAR(200), 
	distance_m INTEGER, 
	raw_json TEXT, 
	fetched_at DATETIME, 
	PRIMARY KEY (id)
);
CREATE TABLE parking_events (
	id INTEGER NOT NULL, 
	vehicle_id INTEGER, 
	arrived_at DATETIME NOT NULL, 
	last_seen_at DATETIME, 
	departed_at DATETIME, 
	lat FLOAT NOT NULL, 
	lon FLOAT NOT NULL, 
	label VARCHAR(32), 
	favorite_name VARCHAR(120), 
	address TEXT, 
	odometer_arrived INTEGER, 
	odometer_departed INTEGER, 
	soc_arrived INTEGER, 
	soc_departed INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(vehicle_id) REFERENCES vehicles (id)
);
CREATE TABLE thg_quotas (
	id INTEGER NOT NULL, 
	vehicle_id INTEGER, 
	year_from INTEGER NOT NULL, 
	year_to INTEGER NOT NULL, 
	amount_eur FLOAT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(vehicle_id) REFERENCES vehicles (id)
);
CREATE TABLE vehicle_syncs (
	id INTEGER NOT NULL, 
	vehicle_id INTEGER, 
	timestamp DATETIME NOT NULL, 
	soc_percent INTEGER, 
	odometer_km INTEGER, 
	is_charging BOOLEAN, 
	charge_power_kw FLOAT, 
	estimated_range_km INTEGER, 
	battery_12v_percent INTEGER, 
	battery_soh_percent FLOAT, 
	total_regenerated_kwh FLOAT, 
	regen_cumulative_kwh FLOAT, 
	consumption_30d_kwh_per_100km FLOAT, 
	location_lat FLOAT, 
	location_lon FLOAT, 
	location_last_updated_at DATETIME, 
	captured_at DATETIME, 
	raw_json TEXT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(vehicle_id) REFERENCES vehicles (id)
);
CREATE TABLE vehicle_trips (
	id INTEGER NOT NULL, 
	vehicle_id INTEGER, 
	trip_date DATE NOT NULL, 
	start_time DATETIME NOT NULL, 
	drive_minutes INTEGER, 
	idle_minutes INTEGER, 
	distance_km FLOAT, 
	avg_speed_kmh FLOAT, 
	max_speed_kmh INTEGER, 
	regen_kwh_per_100km FLOAT, 
	consumption_kwh_per_100km FLOAT, 
	start_soc FLOAT, 
	end_soc FLOAT, 
	start_place VARCHAR(120), 
	end_place VARCHAR(120), 
	source VARCHAR(32), 
	fetched_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_vehicle_trips_vehicle_start UNIQUE (vehicle_id, start_time), 
	FOREIGN KEY(vehicle_id) REFERENCES vehicles (id)
);
INSERT INTO "vehicle_trips" VALUES(1,1,'2026-10-01','2026-10-01 06:00:00',NULL,NULL,42.5,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "vehicle_trips" VALUES(2,2,'2026-10-05','2026-10-05 07:00:00',NULL,NULL,12.0,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "vehicle_trips" VALUES(3,1,'2026-11-02','2026-11-02 08:00:00',NULL,NULL,80.0,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
CREATE TABLE vehicles (
	id INTEGER NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	brand VARCHAR(32), 
	model VARCHAR(64), 
	color VARCHAR(7), 
	icon VARCHAR(40), 
	battery_kwh FLOAT, 
	battery_kwh_gross FLOAT, 
	battery_chemistry VARCHAR(16), 
	battery_cells_series INTEGER, 
	distance_source_unit VARCHAR(2), 
	history_unit_fixed_at DATETIME, 
	battery_soh_baseline FLOAT, 
	battery_co2_per_kwh FLOAT, 
	max_ac_kw FLOAT, 
	fossil_co2_per_km FLOAT, 
	recuperation_kwh_per_km FLOAT, 
	api_brand VARCHAR(32), 
	api_username VARCHAR(120), 
	api_password VARCHAR(120), 
	api_pin VARCHAR(40), 
	api_region VARCHAR(8), 
	api_vin VARCHAR(40), 
	api_key_valid_until VARCHAR(10), 
	auto_sync BOOLEAN, 
	remote_control_enabled BOOLEAN DEFAULT '0' NOT NULL, 
	wallbox_link_enabled BOOLEAN DEFAULT '0' NOT NULL, 
	wallbox_device_key VARCHAR(64), 
	wallbox_exclusive BOOLEAN DEFAULT '0' NOT NULL, 
	is_archived BOOLEAN NOT NULL, 
	first_registered_at DATE, 
	acquired_at DATE, 
	retired_at DATE, 
	notes TEXT, 
	created_at DATETIME, 
	PRIMARY KEY (id)
);
INSERT INTO "vehicles" VALUES(1,'Car A',NULL,NULL,'#0d6efd',NULL,64.0,NULL,NULL,NULL,NULL,NULL,100.0,NULL,11.0,164.0,0.086,NULL,NULL,NULL,NULL,NULL,NULL,NULL,1,0,0,NULL,0,0,NULL,NULL,NULL,NULL,'2026-12-01 18:52:21.333358');
INSERT INTO "vehicles" VALUES(2,'Car B',NULL,NULL,NULL,NULL,42.0,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,0,0,NULL,0,0,NULL,NULL,NULL,NULL,NULL);
CREATE TABLE wallbox_charges (
	id INTEGER NOT NULL, 
	source_id VARCHAR(64) NOT NULL, 
	device_key VARCHAR(64) NOT NULL, 
	start_ts INTEGER NOT NULL, 
	end_ts INTEGER NOT NULL, 
	energy_kwh FLOAT, 
	solar_kwh FLOAT, 
	battery_kwh FLOAT, 
	grid_kwh FLOAT, 
	cost_eur FLOAT, 
	cost_model VARCHAR(16), 
	coverage FLOAT, 
	avg_power_w FLOAT, 
	peak_power_w FLOAT, 
	session_count INTEGER, 
	charge_id INTEGER, 
	vehicle_id INTEGER, 
	match_state VARCHAR(16), 
	match_note VARCHAR(200), 
	match_delta_s INTEGER, 
	prev_kwh_loaded FLOAT, 
	prev_total_cost FLOAT, 
	prev_eur_per_kwh FLOAT, 
	prev_needs_review BOOLEAN, 
	prev_charge_type VARCHAR(2), 
	prev_co2_g_per_kwh INTEGER, 
	applied_at DATETIME, 
	undone_at DATETIME, 
	fetched_at DATETIME, 
	matched_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_wallbox_charge UNIQUE (device_key, source_id), 
	FOREIGN KEY(charge_id) REFERENCES charges (id), 
	FOREIGN KEY(vehicle_id) REFERENCES vehicles (id)
);
CREATE TABLE weather_cache (
	id INTEGER NOT NULL, 
	date DATE NOT NULL, 
	lat_key VARCHAR(20) NOT NULL, 
	lon_key VARCHAR(20) NOT NULL, 
	temp_mean_c FLOAT, 
	fetched_at DATETIME, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_geocode_cache_lat_key ON geocode_cache (lat_key);
CREATE INDEX ix_geocode_cache_lon_key ON geocode_cache (lon_key);
CREATE INDEX ix_ocm_cache_lat_key ON ocm_cache (lat_key);
CREATE INDEX ix_ocm_cache_lon_key ON ocm_cache (lon_key);
CREATE INDEX ix_weather_cache_date ON weather_cache (date);
CREATE INDEX ix_discarded_readings_source_id ON discarded_readings (source_id);
CREATE INDEX ix_discarded_readings_device_key ON discarded_readings (device_key);
CREATE INDEX ix_discarded_readings_end_ts ON discarded_readings (end_ts);
CREATE INDEX ix_charges_date ON charges (date);
CREATE INDEX ix_charges_wallbox_charge_id ON charges (wallbox_charge_id);
CREATE INDEX ix_charges_vehicle_id ON charges (vehicle_id);
CREATE INDEX ix_vehicle_syncs_vehicle_id ON vehicle_syncs (vehicle_id);
CREATE INDEX ix_vehicle_syncs_timestamp ON vehicle_syncs (timestamp);
CREATE INDEX ix_thg_quotas_vehicle_id ON thg_quotas (vehicle_id);
CREATE INDEX ix_parking_events_arrived_at ON parking_events (arrived_at);
CREATE INDEX ix_parking_events_departed_at ON parking_events (departed_at);
CREATE INDEX ix_parking_events_vehicle_id ON parking_events (vehicle_id);
CREATE INDEX ix_vehicle_trips_vehicle_id ON vehicle_trips (vehicle_id);
CREATE INDEX ix_vehicle_trips_start_time ON vehicle_trips (start_time);
CREATE INDEX ix_vehicle_trips_trip_date ON vehicle_trips (trip_date);
CREATE INDEX ix_maintenance_log_date ON maintenance_log (date);
CREATE INDEX ix_maintenance_log_vehicle_id ON maintenance_log (vehicle_id);
CREATE INDEX ix_obd_readings_timestamp ON obd_readings (timestamp);
CREATE INDEX ix_obd_readings_vehicle_id ON obd_readings (vehicle_id);
CREATE INDEX ix_wallbox_charges_charge_id ON wallbox_charges (charge_id);
CREATE INDEX ix_wallbox_charges_start_ts ON wallbox_charges (start_ts);
CREATE INDEX ix_wallbox_charges_source_id ON wallbox_charges (source_id);
CREATE INDEX ix_wallbox_charges_match_state ON wallbox_charges (match_state);
CREATE INDEX ix_wallbox_charges_vehicle_id ON wallbox_charges (vehicle_id);
COMMIT;
