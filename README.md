# SNMP Sensors for Home Assistant

Custom integration that reads sensors from any SNMP v2c device and is set up in the UI. The SNMP integration of
Home Assistant itself only offers sensors in YAML.

- one entry per device, any number of sensors below it, all on one device page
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
| Name | name of the device in Home Assistant |
| Host | IP address or host name (IPv4, port 161) |
| Community | read community, often `public` |
| Poll every | 1 to 1440 minutes, default 5 |

Then add sensors to the entry (**Add sensor**):

| Field | Description |
| :---- | :---------- |
| Label | name of the sensor; for a table it follows the row name (`Disk 1 Health`), for temperature tables it only labels the entry |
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

This gives `System temperature`, `Disk 1 temperature`, `Disk 2 temperature` and so on. DSM does not list the drives in
the order of their bays, which is why the index is of no use.

## Good to know

- A row that disappears becomes unavailable, a new row gets its sensor at the next poll.
- If two rows have the same name, neither gets a value.
- Tables may have up to 500 rows.
- If one sensor or table cannot be read, only its sensors are unavailable.
- SNMP v2c sends the community unencrypted. Use a read-only community.
- Not supported: SNMP v1 and v3, writing, value conversion (a device that reports tenths of a degree shows tenths).

License: WTFPL.
