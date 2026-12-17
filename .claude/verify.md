# ha-snmp-sensors — Verify-Kontrakt

Diese Datei sagt Prüf-Agents, was in diesem Repo gilt. Was hier nicht steht, wird nicht geraten.
Öffentliches Repo: keine echten Hosts, Communities, Seriennummern oder Namen, auch nicht in Tests und Commits.
Beispieladressen kommen aus `192.0.2.0/24`.

## Prüfen

```bash
uv run -q --python 3.14 --no-project --with-requirements requirements_test.txt python -m pytest -q -p no:cacheprovider
```

- Stand 2026-12-17: 56 grün (HA 2026.12.2).
- `requirements_test.txt` pinnt `pytest-homeassistant` (Paketversion = HA-Version) und `pysnmp` in der Version aus
  `homeassistant/components/snmp/manifest.json` derselben HA-Version. Beide ziehen zusammen mit; `hacs.json` →
  `homeassistant` ist die Mindestversion.
- Das Manifest nennt `pysnmp` absichtlich nicht: HA installiert die Pakete aus `after_dependencies: ["snmp"]` mit
  (`homeassistant/requirements.py`), so läuft immer die Version, die HA selbst nutzt.
- `pytest.ini` braucht `-p no:respx`, sonst bricht der Start am httpx-Alias.
- `tests/test_protocol.py` prüft `client.py` mit dem echten pysnmp gegen einen kleinen SNMP-Agenten auf 127.0.0.1 (Walk,
  Fehler mitten im Walk, Endlosschleife, Umsortieren, falsche Community, Fehler aus pysnmp). Die übrigen Tests
  ersetzen das Netz durch ein erfundenes Gerät (`tests/conftest.py`).
- Nach Änderungen an `client.py` gehört ein Lesetest gegen ein echtes Gerät dazu: einzelner Wert, Tabelle, falsche
  Community.
- `hassfest` lokal (Beleg 2026-12-17: „Invalid integrations: 0“), Core-Skripte im Tag der Testversion:

  ```bash
  git clone -q --depth 1 --branch 2026.12.2 --filter=blob:none --sparse https://github.com/home-assistant/core.git <tmp>/core
  git -C <tmp>/core sparse-checkout set script packages/hassfest homeassistant/components/snmp
  cd <tmp>/core && PYTHONPATH=packages/hassfest uv run -q --python 3.14 --no-project --with-requirements <repo>/requirements_test.txt \
    --with ruff --with tqdm python -m script.hassfest --integration-path <repo>/custom_components/snmp_sensors
  ```

- GitHub Actions (`.github/workflows/validate.yml`): hassfest, HACS-Prüfung (gilt auch für den Marketplace), pytest.

## Deploy (führt niemand automatisch aus)

- Version: `custom_components/snmp_sensors/manifest.json` → `version`; vor jedem Ausrollen hochzählen. Der Release-Tag
  heißt `v<version>`.
- Weg: Tag und GitHub-Release, dann als eigenes Repository über den Marketplace.
- Beleg, dass der Stand läuft: Eintrag im Zustand `loaded` (Config-Entries-API), Sensoren mit Zahl, keine Meldung von
  `snmp_sensors` im Systemlog und `/config/custom_components/snmp_sensors/manifest.json` mit der erwarteten `version`.
