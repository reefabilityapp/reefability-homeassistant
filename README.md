# Reefability for Home Assistant

See your reef tanks in Home Assistant: the latest readings, tasks, out-of-range readings and alerts from [Reefability](https://reefability.com), feed mode buttons, and services to log a test result, tick a task off or ask Reefer AI. You can also send Home Assistant sensors (probes, room climate, leak sensors) to Reefability.

## Install (HACS)

1. In Home Assistant open **HACS > Integrations**, then the menu (three dots) > **Custom repositories**.
2. Add this repository's URL with the category **Integration**.
3. Find **Reefability** in HACS and download it.
4. Restart Home Assistant.
5. Go to **Settings > Devices & services > Add integration** and pick **Reefability**.

Manual install: copy `custom_components/reefability` into your Home Assistant `config/custom_components/` folder and restart.

## Connect your account

1. In the Reefability app open **More > Home Assistant > Create token**.
2. Copy the token (48 characters) and paste it into Home Assistant.

The token only works for Home Assistant and you can remove it in the app at any time. If you remove it, Home Assistant asks you for a new one under Settings > Devices & services.

## What appears

Each tank becomes a device (manufacturer Reefability, model Reef tank). Data refreshes every 5 minutes; leak and device-offline alerts are checked every minute.

**Sensors**, one per reading the tank has (Alkalinity, Calcium, Magnesium, Nitrate, Phosphate, Temperature, Salinity, pH, Potassium, Ammonia, Nitrite and any other test you log):

- The value in your unit (°F or °C, ppm, dKH, SG, mV ...), shown with the same digits as the app. Values are never rounded up.
- Attributes: `status` (ok, high or low), `ideal_low` and `ideal_high` (your ideal range), `ideal_range_source`, `measured_at`, `source` (the device or test kit).
- A reading Reefability flags as a probe problem (Check probe in the app, for example a salinity probe reading 1.000 SG) is never shown as the value. The sensor keeps the newest trustworthy reading and sets `check_probe` to true, with `suspect_value` and `suspect_at`. When every recent reading of a parameter is suspect, the sensor turns unavailable.
- A reading that stops being reported turns unavailable instead of disappearing.

Plus, per tank: **Tasks due today**, **Tasks overdue** (with a `tasks` attribute listing id, name and due date of the first few) and **Readings out of range** (with the reading names).

**Binary sensors**, per tank:

- **Out of range**: on when any reading is outside its ideal range.
- **Leak**: on when Reefability has a leak alert for the tank.
- **Device offline**: on when a connected controller or device is offline. Attributes list the alerts.

**Power** (when the tank has equipment with a wattage in Reefability):

- **Power**, per tank: what the equipment draws right now, in watts. A device that reports its draw (a controller outlet, a smart plug, a light) counts with its real reading; the others count with their rating, and a heater without a reading counts for a third of its rating because it cycles. The attributes say how much of the number is measured (`measured_watts`), whether any rating went into it (`estimated`), and which devices were counted by their rating (`rated_devices`).
- **<Device> power**, one per device that reports its draw. It shows the reading from the last 3 hours and turns unknown when the reading is older; it never falls back to the rating. To see a device in the Energy dashboard, make an energy sensor from it with Home Assistant's **Integral** helper.

**Dosing**, three sensors per active product in your dosing plan:

- **<Product> left**: what is left in the container, in mL (the app lowers it with every dose).
- **<Product> days left**: how long that lasts at the plan's daily amount.
- **<Product> given today**: mL dosed today, with `planned_ml_per_day`, `doses_per_day` and `done_today` as attributes.

**Daily brief**, per tank: the headline of today's Reef Brief as the state, with the short `summary` and the full `text` as attributes, ready for a speaker to read out.

**To-do list**, per tank: every open task due in the next 60 days, overdue ones included. Ticking a task off completes it in Reefability. Renaming a task or changing its date is done in the app.

**Calendar**, per tank: the same tasks as all-day events on their due date. An overdue task shows on today, with the day it was due in its description.

**Alert events**, per tank: an **Alert** event entity that fires `leak_detected`, `leak_cleared`, `device_offline` and `device_online`, with the name of the sensor or device. Leak and offline alerts are checked every minute, so the Leak and Device offline sensors and these events react within about a minute instead of waiting for the 5-minute refresh.

**Buttons**, per tank: **Start feed mode** and **Stop feed mode**. These need a Reefability Display connected to the tank; without one, Home Assistant shows a message saying so.

## Services

`reefability.log_reading`: save a test result.

```yaml
action: reefability.log_reading
data:
  device_id: <your tank device>   # or tank_id: 1
  parameter: Alkalinity           # Alkalinity, Calcium, Magnesium, Nitrate, Phosphate, Temperature, Salinity, pH, ORP, Potassium, Ammonia, Nitrite
  value: 8.2
  unit: dKH                       # optional; without it the tank's usual unit is used
```

`reefability.complete_task`: tick a task off. Task ids are on the Tasks sensors' `tasks` attribute.

```yaml
action: reefability.complete_task
data:
  task_id: 1002
```

`reefability.ask`: ask Reefer AI a short question. It returns `answer`.

```yaml
action: reefability.ask
data:
  device_id: <your tank device>
  question: Is my alkalinity stable this week?
response_variable: reefer
```

## Ready-made automations

Four blueprints come with the integration. Import one from **Settings > Automations & scenes > Blueprints > Import blueprint** with its address:

| Blueprint | What it does | Address |
| --- | --- | --- |
| Act on a tank leak | Runs your actions as soon as a leak is reported: announce it, flash lights, stop a pump | `https://github.com/reefabilityapp/reefability-homeassistant/blob/main/blueprints/automation/reefability/leak_alert.yaml` |
| Remind me of overdue tasks | Once a day, when tasks are overdue | `https://github.com/reefabilityapp/reefability-homeassistant/blob/main/blueprints/automation/reefability/overdue_tasks.yaml` |
| Dosing container runs low | When a product has fewer days left than you choose | `https://github.com/reefabilityapp/reefability-homeassistant/blob/main/blueprints/automation/reefability/dosing_refill.yaml` |
| Read the daily brief aloud | A speaker reads the tank's brief at the time you pick | `https://github.com/reefabilityapp/reefability-homeassistant/blob/main/blueprints/automation/reefability/morning_brief.yaml` |

## Send to Reefability

Open **Settings > Devices & services > Reefability > Configure**.

1. Pick the tank (only asked when you have more than one).
2. Pick the Home Assistant entities to send to it:
   - **Tank probes**: one sensor each for water temperature, salinity, pH, ORP, alkalinity, calcium, magnesium, nitrate, phosphate, potassium. Units are converted for you (for example °C to °F, ppt to SG, meq/L to dKH).
   - **Room**: room temperature, room humidity, CO2.
   - **Leak sensors**: moisture binary sensors. When one turns wet, Reefability sends you an urgent push.
   - **Power** and **Other**: kept by Reefability for later use.

Run Configure again to link sensors to another tank; each tank keeps its own list.

Changes are sent within 30 seconds (a leak sensor straight away), and every linked entity is sent again every 15 minutes so readings keep arriving when nothing changes. Reefability keeps at most one reading per sensor every 10 minutes. Unavailable or unknown states are skipped.

## Privacy

The integration talks only to the Reefability API (reefability.com) over HTTPS with your token. It sends nothing until you link entities under Configure, and then only those entities.

## Licence

MIT, see [LICENSE](LICENSE). Full install guide: [reefability.com/home-assistant](https://reefability.com/home-assistant).
