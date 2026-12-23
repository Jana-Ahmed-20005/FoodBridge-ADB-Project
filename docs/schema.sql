
-- Logical schema reference (SQL-like notation; implemented by the project catalog).
CREATE TABLE regions (region_id INT NOT NULL, name VARCHAR NOT NULL);
CREATE TABLE warehouses (warehouse_id INT NOT NULL, region_id INT NOT NULL, name VARCHAR NOT NULL, capacity_kg FLOAT, cold_storage BOOL);
CREATE TABLE donors (donor_id INT NOT NULL, region_id INT NOT NULL, name VARCHAR NOT NULL, donor_type VARCHAR);
CREATE TABLE charities (charity_id INT NOT NULL, region_id INT NOT NULL, name VARCHAR NOT NULL, capacity_kg FLOAT);
CREATE TABLE food_categories (category_id INT NOT NULL, name VARCHAR NOT NULL, perishable BOOL, max_temp_c FLOAT, shelf_life_hours INT);
CREATE TABLE donations (donation_id INT NOT NULL, donor_id INT NOT NULL, category_id INT NOT NULL, original_kg FLOAT NOT NULL, donated_at VARCHAR, expires_at VARCHAR);
CREATE TABLE inventory (inventory_id INT NOT NULL, donation_id INT NOT NULL, warehouse_id INT NOT NULL, available_kg FLOAT NOT NULL, safety_status VARCHAR NOT NULL);
-- inventory.safety_status CHECK IN ('SAFE','QUARANTINED','EXPIRED','DISCARDED')
CREATE TABLE allocations (allocation_id INT NOT NULL, charity_id INT NOT NULL, inventory_id INT NOT NULL, quantity_kg FLOAT NOT NULL, status VARCHAR NOT NULL, created_at VARCHAR);
CREATE TABLE transfers (transfer_id INT NOT NULL, donation_id INT NOT NULL, from_inventory_id INT NOT NULL, to_inventory_id INT NOT NULL, quantity_kg FLOAT NOT NULL, status VARCHAR NOT NULL, created_at VARCHAR);
CREATE TABLE shipments (shipment_id INT NOT NULL, allocation_id INT NOT NULL, shipment_type VARCHAR NOT NULL, status VARCHAR NOT NULL, created_at VARCHAR, receipt_object_id VARCHAR);
CREATE TABLE charity_needs (need_id INT NOT NULL, charity_id INT NOT NULL, category_id INT NOT NULL, quantity_kg FLOAT NOT NULL, week_start VARCHAR);
CREATE TABLE temperature_readings (reading_id INT NOT NULL, inventory_id INT NOT NULL, sensor_id VARCHAR, ts VARCHAR NOT NULL, temp_c FLOAT NOT NULL);
CREATE TABLE inventory_events (event_id INT NOT NULL, inventory_id INT NOT NULL, event_type VARCHAR NOT NULL, quantity_kg FLOAT NOT NULL, safety_status VARCHAR, ts VARCHAR NOT NULL);
