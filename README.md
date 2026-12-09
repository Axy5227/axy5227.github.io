# Ovn & Bord

Restaurantprototype med engelsksproget menukort, afhentningsbestilling, valgfri Stripe Checkout og et engelsksproget adminområde. Python 3.10 eller nyere. Appen bruger standardbiblioteket og SQLite.

## Start lokalt

```powershell
python -m pip install -r requirements.txt
python app.py
```

Åbn `http://127.0.0.1:8030/`. Administrationen ligger på `/admin`. Den leverede lokale demo er klargjort med det aftalte login. Brug `python app.py --set-admin` til at oprette en adminkonto ved ny installation eller vælge en ny adgangskode. Kommandoen afslutter eksisterende adminsessioner.

Ordrer, åbningstider og tilgængelighed gemmes i `restaurant.sqlite3`. Brug eventuelt `--db sti\til\restaurant.sqlite3` til en separat database. Adminoversigten henter nye ordrer hvert fjerde sekund. Åbningstider og afhentning vises i lokal tid i Vietnam. Administrationen kan sætte ordreflowet på pause og ændre den forventede tilberedningstid. Afhentning skal passe inden for dagens åbningstid.

## Tilpas restauranten

Redigér menuen i `menu.json`, hvor priser angives i hele VND. Størrelser, ekstra tilvalg og kombinationer ligger i `menu_options.py`. Retternes beskrivelser og brugerfladen har engelsk, dansk og vietnamesisk i `translations.txt`. Genstart appen efter kildeændringer. Tilpas restaurantens faktiske adresse og kontakt i `index.html`.

`python main.py` kan bruges som startfil i PyCharm. Hvis Streamlit er installeret, åbner `streamlit run app.py` en enkel startside med et link til den separate bestillingsserver.

## Aktivér onlinebetaling

Start den lokale undervisningsdemo med `python app.py --demo-payments` for at vise simuleret kort- og QR-betaling. QR-grafikken indeholder ingen betalingsoplysninger. Metoderne er kun tilgængelige på loopback og er adskilt fra rigtige Stripe-betalinger.

Onlinebetaling vises, når følgende miljøvariabler er sat før start.

| Variabel | Værdi |
| --- | --- |
| `RESTAURANT_STRIPE_KEY` | Hemmelig Stripe-nøgle fra restaurantens egen konto. Brug testnøglen under afprøvning. |
| `RESTAURANT_STRIPE_WEBHOOK` | Signeringsnøglen til restaurantens Stripe-webhook. |
| `RESTAURANT_PUBLIC_URL` | HTTPS-adressen, hvor appen er tilgængelig. |

Konfigurér Stripe til at sende `checkout.session.completed` til `/api/stripe-webhook` på samme HTTPS-adresse. Kør med `--secure-cookie` bag HTTPS og sørg for, at det offentlige værtsnavn videresendes til appen. Onlineordrer vises i administrationen, når Stripe har bekræftet betalingen. Tilbagebetaling håndteres i Stripe Dashboard. Projektet er beregnet til lokal afprøvning.

## Foto

`hero.webp` er genereret med det indbyggede ImageGen-værktøj. Prompten bad om fotorealistisk, rustik italiensk restaurantfotografering med en napolitansk pizza, tomater, basilikum og mozzarella på et mørkt olivengrønt træbord, med naturligt vindueslys og uden tekst eller logoer.
