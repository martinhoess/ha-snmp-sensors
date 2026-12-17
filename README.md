# SNMP Sensors for Home Assistant

Custom integration that reads sensors from any SNMP v2c device and is set up in the UI. The SNMP integration of
Home Assistant itself only offers sensors in YAML.

- one entry per SNMP device, any number of sensors and tables below it, each with its own device page
- single values (one OID) and whole tables: a second OID gives the row names, every row becomes a sensor
- table rows are matched **by name, not by index**, so a sensor keeps its value when the device reorders its table
- polling interval per device
- read only

<!-- ha-marketplace:exclude-start -->
## Installation

Requires Home Assistant 2026.12 or later.

Marketplace: Settings → Marketplace → add this repository as a custom repository (type integration),
install, restart Home Assistant.
Manually: copy `custom_components/snmp_sensors` into your `custom_components` folder and restart.
<!-- ha-marketplace:exclude-end -->

## Setup

Settings → Devices & services → Add integration → SNMP Sensors.

| Field | Description |
| :---- | :---------- |
| Name | goes in front of every label, e.g. `NAS` |
| Host | IP address or host name (IPv4, port 161) |
| Community | read community, often `public` |
| Poll every | 1 to 1440 minutes, default 5 |

Then add sensors to the entry (**Add sensor**):

| Field | Description |
| :---- | :---------- |
| Label | name of the sensor or table, e.g. `Disks`; it becomes a device with the entry name in front, e.g. `NAS Disks` |
| Type | temperature in °C, or any other value |
| OID | the value, or for a table the column with the values |
| Name OID | tables only: the column with the row names |
| Unit | other values only; without a unit the value may be text |

Every input is read from the device once before it is saved. Device and sensors can be changed later
(**Reconfigure**).

### Example: Synology NAS

Temperatures of the system and of all drives, from the
[Synology MIB guide](https://global.download.synology.com/download/Document/Software/DeveloperGuide/Firmware/DSM/All/enu/Synology_DiskStation_MIB_Guide.pdf):

| Label | Type | OID | Name OID |
| :---- | :--- | :-- | :------- |
| System | Temperature | `1.3.6.1.4.1.6574.1.2.0` | |
| Disks | Temperature | `1.3.6.1.4.1.6574.2.1.1.6` | `1.3.6.1.4.1.6574.2.1.1.2` |

With the name `NAS` this gives the device `NAS System` with one temperature and the device `NAS Disks` with
`Disk 1 temperature`, `Disk 2 temperature` and so on. DSM does not list the drives in
the order of their bays, which is why the index is of no use.

## Good to know

- A row that disappears becomes unavailable, a new row gets its sensor at the next poll.
- If two rows have the same name, neither gets a value, the other rows do. The dialog refuses the table only if no other
  row has a value.
- Tables may have up to 500 rows.
- If one sensor or table cannot be read, only its sensors are unavailable.
- SNMP v2c sends the community unencrypted. Use a read-only community.
- Not supported: SNMP v1 and v3, writing, value conversion (a device that reports tenths of a degree shows tenths).

## Upgrading from 0.1.0

0.1.0 put all sensors on one device. They move to their new devices by themselves and keep their entity IDs, the old
device stays behind empty. To get rid of it, remove the entry and add it again; the sensors then get new entity IDs.

License: WTFPL.
