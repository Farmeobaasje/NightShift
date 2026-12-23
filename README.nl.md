<div align="center">

<img src="docs/images/logo.png" alt="Logo van NightShift" width="150">

# NightShift

**Een zelfstandige ontwikkelaar op je eigen Windows-pc.**

Jij beschrijft wat je wilt. Een lokaal AI-model bouwt het, en NightShift controleert elke ronde zelf.

[Installeren](#installeren) · [Eerste run](#je-eerste-run) · [Handleiding](docs/handleiding/Handleiding.html) · [English](README.md)

</div>

![Resultaten van een voorbeeldrun](docs/images/results-nl.webp)

> [!NOTE]
> Dit is een **releasekandidaat**. Maak een back-up van elk project waar je NightShift aan laat werken.

## Wat het doet

- **Projecten bouwen of verbeteren**, vanaf een lege map of in een bestaand project: websites, Node.js, Python, Go, Rust en .NET.
- **Werken in sessies met duidelijke eisen.** Een sessie sluit als alle criteria gehaald zijn, of als jij haar zelf afrondt.
- **Zelf controleren** met builds, tests, HTTP-verzoeken en metingen in een echte browser. Wat het model beweert, telt niet als bewijs.
- **Lokale modellen gebruiken** via Ollama, of via llama.cpp met LoRA-adapters.
- **Hulp inschakelen als jij dat toestaat:** Codex, Claude Code of een OpenAI-compatibele API.
- **Je project beschermen.** Standaard werkt een run in een kopie. Overnemen begint met een back-up en een proefrun.

## Wat je nodig hebt

- Windows 10 of 11, 64-bit
- Python 3.12 of nieuwer, Docker Desktop, Ollama en Git
- Aanbevolen: een NVIDIA-videokaart met 12–16 GB videogeheugen, 32 GB werkgeheugen en 100 GB vrije schijfruimte

## Installeren

1. Kies op deze pagina **Code → Download ZIP** en pak de hele ZIP uit.
2. Dubbelklik op **`Install.cmd`**.
3. Kies een map met genoeg ruimte. De installer meldt wat ontbreekt en vraagt het eerst voordat er iets geïnstalleerd wordt.
4. Start Docker Desktop en wacht op **Engine running**.
5. Haal een model op dat op je videokaart past, bijvoorbeeld:

   ```powershell
   ollama pull qwen3.5:9b
   ```

6. Open **NightShift** op je bureaublad.

Meer uitleg staat in [docs/INSTALLATIE.md](docs/INSTALLATIE.md).

## Je eerste run

1. Kies **Project starten → Nieuw project bouwen**.
2. Laad het voorbeeld **"Voorbeeld — portfolio-website vanaf nul"**.
3. Kies je model en sta downloads toe. De eerste keer is dat ongeveer 2 GB.
4. Controleer het plan en start de run.

Je kunt het venster sluiten; de run gaat door. Bekijk het resultaat daarna altijd zelf.

## Privacy en veiligheid

- NightShift is alleen bereikbaar vanaf je eigen pc.
- Zonder hulp van buitenaf blijft het modelwerk op je pc. Met Codex, Claude Code of een API gaan je opdracht en delen van je code naar die dienst.
- Bij **direct in de projectmap werken** is er geen kopie. Maak dan eerst zelf een back-up.
- **Volledige toegang** geeft een hulp toegang tot je hele pc.

## Meer lezen

- [Geïllustreerde handleiding](docs/handleiding/Handleiding.html): download de repository en open dit bestand in je browser.
- [Installeren, bijwerken en problemen oplossen](docs/INSTALLATIE.md)
- [Plannen en criteria](docs/PLANS.md), [architectuur](docs/ARCHITECTURE.md) en [beveiliging](SECURITY.md) (Engels)

## Licentie

NightShift valt onder de [MIT-licentie](LICENSE). Software van derden staat in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
