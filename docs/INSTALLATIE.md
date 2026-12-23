# NightShift installeren

[English](INSTALL.md)

## 1. Installeer de benodigde programma's

Voer deze opdrachten één voor één uit, of laat de installer ze aanbieden:

```powershell
winget install Python.Python.3.12
```
```powershell
winget install Docker.DockerDesktop
```
```powershell
winget install Ollama.Ollama
```
```powershell
winget install Git.Git
```

Start Windows opnieuw op na het installeren van Docker Desktop en open het één keer, zodat WSL 2 klaar is.

## 2. Start de installer

Pak de hele ZIP uit en dubbelklik op `Install.cmd`. De installer:

1. controleert Python, Docker, Ollama, Git, Node.js, Codex en Edge;
2. vraagt een hoofdmap (standaard `%USERPROFILE%\AI-Development`);
3. kopieert het programma naar `<hoofdmap>\Launcher\NightShift-<versie>`;
4. bewaart je gegevens in `<hoofdmap>\NightShift`;
5. controleert of alle modules laden;
6. maakt snelkoppelingen op het bureaublad en in het Startmenu.

Zonder vragen:

```powershell
powershell -ExecutionPolicy Bypass -File .\Install.ps1 -Root "D:\AI-Development" -Yes
```

| Optie | Betekenis |
|---|---|
| `-Root <map>` | De hoofdmap |
| `-Yes` | Niets vragen. Ontbrekende software wordt dan **niet** geïnstalleerd. |
| `-NoShortcuts` | Geen snelkoppelingen maken |
| `-SkipPrereqs` | De softwarecontrole overslaan. Python blijft verplicht. |

## 3. Haal een model op

```powershell
ollama pull qwen3.5:9b
```

Een 9B-model met 64k context past in 16 GB videogeheugen. Op de pagina **Modellen** kun je testen wat een model echt kan.

## 4. Optioneel: Codex koppelen

Hiervoor heb je Node.js en een ChatGPT-abonnement nodig.

```powershell
npm i -g @openai/codex
```
```powershell
codex login
```

## Eerste run

Open NightShift, kies **Project starten → Nieuw project bouwen** en laad **"Voorbeeld — portfolio-website vanaf nul"**. Kies je model, sta downloads toe en start de run.

## Bijwerken

1. Wacht tot runs klaar zijn en stop de service bij **Instellingen**.
2. Download de nieuwe versie en start `Install.cmd` met dezelfde hoofdmap.

Je gegevensmap blijft staan.

## Verwijderen

Stop de service bij **Instellingen** en voer daarna uit:

```powershell
powershell -ExecutionPolicy Bypass -File "<programmamap>\Uninstall.ps1"
```

Je gegevens blijven staan, tenzij je `-RemoveData` toevoegt en dat bevestigt. Daarmee wis je alle runs definitief.

## Problemen oplossen

| Probleem | Oplossing |
|---|---|
| Docker reageert niet | Start Docker Desktop en wacht op **Engine running**. |
| Downloads niet goedgekeurd | Sta downloads toe bij het starten van de run. |
| Model ontbreekt | Controleer of Ollama draait en haal het model op. |
| Erg traag | Kies een kleiner model of een kleinere context. Sluit games en andere zware programma's. |
| Mission Control opent niet | Start `Start-MissionControl.cmd` in de programmamap. Controleer of poort 8766 bezet is. |
| "Er loopt al een run" | Open die run en stop hem of ga ermee verder. |
| Codex niet gevonden of niet ingelogd | Herhaal stap 4 en controleer de versie bij **Instellingen**. |
