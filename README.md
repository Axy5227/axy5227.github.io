# Nordic Napels

Restaurantprototype med engelsksproget menukort, afhentningsbestilling, valgfri Stripe Checkout og et engelsksproget adminområde. Python 3.10 eller nyere. Appen gemmer data i Supabase Postgres og kan også startes via Streamlit.

## Start lokalt eller på Streamlit

```powershell
python -m pip install -r requirements.txt
python -m streamlit run main.py
```

Brug `main.py` på Streamlit Community Cloud. Appen serverer det originale menukort,
CSS, JavaScript og API fra samme kodebase. Den kan også køres direkte med `python main.py`.

## Supabase

Find Postgres-forbindelsesstrengen under **Connect → Session pooler** i Supabase.
Angiv den som `SUPABASE_DATABASE_URL` i Streamlit Secrets, i projektets `.streamlit/secrets.toml` ved lokal kørsel eller som en miljøvariabel.
Brug databaseforbindelsesstrengen med databaseadgangskode. Gem den uden for Git.
Ordrer, bookinger, gavekort, adminsessioner og uploadede billeder gemmes i Postgres.
Browseren kalder restaurantens eksisterende API.

Ved første start opretter appen tabeller i sit eget Supabase-skema. Streamlit
starter som standard i undervisningstilstand og bruger skemaet `nordic_napels_demo`.
Åbn **Admin login** nederst på forsiden for at se underviserens login til `Testadmin`.
Kundeklubben viser på samme måde et testlogin (`TEST_EMAIL` i `club.py`). Kontoen er fælles, og
hvis den slettes, bliver den oprettet på ny ved næste login. De tidligere SQLite-filer læses ikke ved normal opstart.

Restauranten har 25 borde med 88 pladser: booths ved indgangen, langborde til
grupper, borde i midten og små borde ved vinduerne. Bordenes placering står i
`TABLES` i `booking_floor.py`. Kør `booking_floor.placement_css()` og kopiér
resultatet til `style.css`, hvis du flytter et bord.

I demoen fylder appen selv bordbookingerne op som i en travl restaurant: fiktive
gæster fra tre dage tilbage til to uger frem, flest til frokost og aften og flere i
weekenden. Gamle bookinger bliver afsluttet af sig selv, og der er altid et par
pladser fri til gæster, der booker online. Det sker, når admin åbner *Table bookings*.

Demoen lægger også fiktive afhentningsordrer ind fra de sidste to dage og frem til
nu, med pizzaer, tilvalg, fravalg af ingredienser, kombimenuer, kort, kontant,
simuleret kort/QR og gavekort. De bruger højst halvdelen af hvert afhentningsvindue,
og ordrer ældre end en uge bliver slettet. Det sker, når admin åbner forsiden eller
*Table bookings*. Fiktive ordrer og bookinger har intet telefonnummer.

Sæt `NORDIC_CLASSROOM_DEMO = "0"` i Secrets for at bruge det separate skema
`nordic_napels` med privat admin. `NORDIC_ADMIN_PASSWORD` opretter brugeren `admin`
i en tom database og skal være 12–256 tegn. `NORDIC_DEMO_PAYMENTS = "1"` aktiverer
simuleret kort- og QR-betaling samt gavekort. Demoen bruger simulerede betalinger
som standard.

## Supabase Auth, Storage og RLS

Alle tre er valgfrie. Uden de nye Secrets kører appen præcis som før.

**Admin-login med Supabase Auth.** Sæt `SUPABASE_URL` (fx `https://<ref>.supabase.co`)
og `SUPABASE_PUBLISHABLE_KEY` (eller den gamle `SUPABASE_ANON_KEY`). Opret
medarbejderne under **Authentication → Users** i Supabase, og skriv deres e-mails
kommasepareret i `NORDIC_ADMIN_EMAILS`. Kun e-mails i tabellen `staff` med
`active = 1` kan logge ind; appen tilføjer adresserne fra `NORDIC_ADMIN_EMAILS` ved
start med rollen `owner`. Når Supabase Auth er slået til, virker den lokale
`admin`-adgangskode ikke længere i den private tilstand. I undervisningsdemoen
virker `Testadmin` / `admin123` stadig; sæt `NORDIC_CLASSROOM_EMAIL` til en
Supabase-bruger med adgangskoden `admin123`, hvis også demo-login skal gå gennem
Supabase. Slå **Allow new users to sign up** fra under Authentication, så kun de
brugere, du selv opretter, findes.

**Billeder i Supabase Storage.** Sæt `SUPABASE_SECRET_KEY` (eller den gamle
`SUPABASE_SERVICE_ROLE_KEY`). Nye billeder fra menueditoren og galleriet gemmes da
i den private bucket `nordic-napels` (skift navn med `SUPABASE_STORAGE_BUCKET`),
som appen selv opretter. Appen henter billederne og viser dem fra sin egen adresse.
Gamle billeder i databasen virker fortsat; flyt dem med
`python app.py --move-images-to-storage`. Kan Storage ikke nås under en upload,
gemmes billedet i databasen som før. Nøglen giver fuld adgang til projektet: gem den
kun i Secrets.

**Row level security.** Ved start slår appen RLS til på alle tabeller, den ejer i sit
skema. Appen forbinder som tabellernes ejer og påvirkes ikke, mens Supabases roller
`anon` og `authenticated` ikke kan se eller ændre rækker. `supabase/rls_nordic_napels_demo.sql`
gør det samme manuelt og fjerner desuden alle rettigheder for de to roller.

## Datamodel

- **Menuen** ligger i `menu_items` (én række pr. ret), `menu_categories`,
  `menu_item_allergens`, `menu_item_translations` og `menu_item_ingredients`
  (ingredienser gæsten kan fravælge). Tilvalg ligger i `option_groups`,
  `option_choices` og `option_choice_allergens`; et tilvalg, der er en anden ret
  (fx pizzaen i en kombimenu), peger på `menu_items.id` og får navnet derfra.
  Rettelser i admin ændrer rækkerne direkte. `menu.json` og `menu_options.json`
  fylder kun tabellerne med retter, der ikke findes endnu, og overskriver aldrig
  noget. En database fra før menutabellerne får sin gamle tabel `menu_overrides`
  flyttet ind i tabellerne én gang, hvorefter den slettes.
- **Månedens pizza** (`monthly.py`): `monthly_pizzas` peger fra en måned (`2027-01`) på en ret i
  kategorien *Pizza of the month*. Retter i den kategori vises og sælges kun i deres måned, og
  afhentningen skal også ligge i måneden. Månederne vælges i admin under *Menu editor*.
- **Arrangementer og catering** (`events.py`): `event_requests` gemmer gæstens forespørgsel og personalets
  tilbud. Gæsten læser og besvarer tilbuddet på en privat side. Der sendes ingen e-mail. Personalet svarer
  under *Event enquiries* i admin.
- **Pizzaskolen** (`school.py`): `class_evenings` er aftenerne og `class_bookings` pladserne. Pladserne tælles
  under skrivelåsen, så en aften ikke kan overbookes. Et gavekort kan betale, og beløbet føres tilbage, hvis
  bookingen eller aftenen aflyses. Aftenerne styres under *Pizza school* i admin.
- **Retter, der bestilles i forvejen** (`preorder.py`): `dish_rules` siger, hvor mange dage før en ret skal
  bestilles, og hvor mange køkkenet laver pr. dag. Dejkittet og den løse dejkugle har hver en regel fra start. Reglerne ændres i admin
  under *Menu editor*. Opskriften ligger på `/dough-kit`.
- **Køkkenets allergengodkendelser** i `allergen_reviews` er et bevidst øjebliksbillede
  med fingeraftryk, så en ændret opskrift kræver ny godkendelse.
- **Bordene i en booking** ligger i `booking_tables` (én række pr. bord). Postgres
  afviser selv to aktive bookinger på samme bord på samme tid. Visningen
  `booking_details` viser bordene som `3,4`. Den gamle kommakolonne er
  flyttet ind i `booking_tables` og slettet.
- **Betaling:** kort og kontant betales ved afhentning, så `paid` bliver 1, når
  ordren markeres som afhentet. Demo og QR er betalt med det samme.
- **Fremmednøgler** binder gavekorthændelser og ventende kundeprofiler til ordren
  og udsolgt-markeringer og allergengodkendelser til retten.
- **Kundeklubben** ligger i `customers`, `customer_sessions` og `rewards`. En gevinst
  hører til en konto og er ledig, reserveret eller brugt. Databasen tillader kun én
  velkomstgevinst pr. konto og pr. telefonnummer. `orders` peger på kunden og gevinsten
  og gemmer rabatten i `discount_amount`.
- **Lykkehjulet** ligger i `club_settings`, `wheel_prizes` og `wheel_spins`.
- Engangsmigreringer registreres i `schema_migrations`, så de kun kører én gang.

## Chatbot

Forsiden har en chatbot nederst til højre, der svarer med Google Gemini
(`GEMINI_MODEL = "gemini-3.5-flash-lite"` i `app.py`). Den kender menuen,
priserne, allergenerne, åbningstiderne og adressen fra databasen og svarer på
sidens sprog. Opret en API-nøgle i Google AI Studio, og angiv den som
`GEMINI_API_KEY` i Streamlit Secrets, i `.streamlit/secrets.toml` eller som
miljøvariabel. Gem den aldrig i Git. Uden nøgle viser chatten en besked om, at
den ikke er sat op. Hver gæst kan sende 20 beskeder pr. 5 minutter.

## Tilpas restauranten

Redigér retter, priser i hele VND, allergener, oversættelser og billeder i admin under *Menu editor*. `menu.json` fylder tabellen `menu_items` i en ny installation. Størrelser, ekstra tilvalg og kombinationer ligger i `menu_options.py`. Retternes beskrivelser og brugerfladen har engelsk, dansk og vietnamesisk i `translations.txt`. Genstart appen efter kildeændringer. Tilpas adresse, kortlink, telefon, parkering og offentlig transport i admin under *Contact and location*. Oplysningerne vises på kundesiden. Adresse, kortlink og telefon vises også på bekræftelserne.

## Aktivér onlinebetaling

Start den lokale undervisningsdemo med `python app.py --demo-payments` for at vise simuleret kort- og QR-betaling. QR-koden åbner siden `/pay` på telefonen, hvor man swiper for at betale. Fra `localhost` kan en telefon ikke nå siden, så brug "Pay on this device" dér. Metoderne er kun tilgængelige på loopback og er adskilt fra rigtige Stripe-betalinger.

Onlinebetaling vises, når følgende miljøvariabler er sat før start.

| Variabel | Værdi |
| --- | --- |
| `RESTAURANT_STRIPE_KEY` | Hemmelig Stripe-nøgle fra restaurantens egen konto. Brug testnøglen under afprøvning. |
| `RESTAURANT_STRIPE_WEBHOOK` | Signeringsnøglen til restaurantens Stripe-webhook. |
| `RESTAURANT_PUBLIC_URL` | HTTPS-adressen, hvor appen er tilgængelig. |

Konfigurér Stripe til at sende `checkout.session.completed` til `/api/stripe-webhook` på samme HTTPS-adresse. Kør med `--secure-cookie` bag HTTPS og sørg for, at det offentlige værtsnavn videresendes til appen. Onlineordrer vises i administrationen, når Stripe har bekræftet betalingen. Tilbagebetaling håndteres i Stripe Dashboard. Projektet er beregnet til lokal afprøvning.

## Foto

`hero.webp` er genereret med det indbyggede ImageGen-værktøj. Prompten bad om fotorealistisk, rustik italiensk restaurantfotografering med en napolitansk pizza, tomater, basilikum og mozzarella på et mørkt olivengrønt træbord, med naturligt vindueslys og uden tekst eller logoer.

## Kør regressionstests

```powershell
python -m unittest discover -s tests -v
```

Testene bruger en midlertidig SQLite-database og en simuleret Stripe-forbindelse.

## Color palette

The interface draws on [Sanzo Wada's *A Dictionary of Color Combinations*, Vol. 1](https://en.seigensha.com/books/978-4-86152-247-5/) and its [combination no. 303](https://wada.ink/palettes/303). Deep Slate Olive anchors the header and headings, Naples Yellow highlights labels, Peach Red accents the navigation, and Neutral Gray defines secondary surfaces. The interface uses a lighter cream for the page and a darker red for white button labels. The values in `style.css` are digital swatches and interface adaptations.

## Køkken og kapacitet

Admin sorterer aktive ordrer efter afhentningstid og kan filtrere på status eller søge på ordrenummer, navn og telefon. Under *Hours and capacity* kan du ændre normal åbningstid, tilberedningstid og antal ordrer pr. kvarter, samt overskrive åbningstiden på bestemte datoer. Ændringer flytter ikke allerede bekræftede afhentninger. Nye kundeordrer, inklusive hurtigst mulig afhentning, bruger den samme kapacitet. Annullerede ordrer frigiver plads. Hvis Stripe aktiveres, skal webhooken også modtage `checkout.session.expired`, så udløbne betalingsreservationer frigives.

## Bordbooking

Gæster booker på /book og får et privat link til bekræftelse og status. Booking bruger restaurantens normale og særlige åbningstider i Vietnam. Der kan reserveres op til 30 kalenderdage inklusive i dag, med ankomst hver halve time, mindst 30 minutters varsel og 90 minutter ved bordet. Admin under /admin/bookings kan ændre siddepladser, gruppegrænse og om onlinebooking er åben. En ny installation har 24 pladser og højst 8 gæster pr. booking. Kapaciteten dækker samlet antal samtidige gæster. Værten fordeler gæsterne på de fysiske borde. Bekræftelsen vises på hjemmesiden.

## Allergengodkendelse

Køkkenet bruger /admin/allergens til at gemme kladder og godkende grundopskrifter og tilvalg. Kombimenuer bruger godkendelserne for deres faste dele og valgte komponenter. En ændring i rettens navn, engelske beskrivelse eller allergenliste i menuredigeringen kræver en ny godkendelse. Kunden ser kun godkendte allergenangivelser. En tom godkendt liste er køkkenets angivelse og er ingen garanti mod krydskontakt.

## Restaurantens billeder og gæsteanmeldelser

Under /admin/showcase kan personalet tilføje egne fotos, gæsteanmeldelser og officielle sociale links. Fotos og anmeldelser kan redigeres eller skjules. En anmeldelse skal have en HTTPS-kilde og en bekræftelse fra den person, der indtaster den. Siden linker til kilden. Sociale links vises i sidefoden. Rettebilleder kan fortsat uploades i menuredigeringen.

## Demogavekort

Ved start med --demo-payments kan gæsten købe et simuleret gavekort under /gift-cards. Koden vises på siden efter købet og kan skrives ned. Den kan indløses i admin under /admin/gift-cards eller bruges i ordrecheckout. Restbeløb betales med kort eller kontant ved afhentning. Ved annullering af en ordre i admin tilbageføres gavekortbeløbet. Supabase gemmer køb, indløsninger, tilbageførsler og saldo før og efter hver post.

## Kundeklub

Gæster opretter en konto på /club med navn, e-mail og adgangskode, bekræfter e-mailen og drejer lykkehjulet én gang. Gevinsten gælder første ordre. Demoen sender ingen rigtige mails: bekræftelseslinket vises i en simuleret indbakke på kundens egen konto (`demo_mail`), virker én gang og udløber efter 24 timer.

Forsiden viser hjulet i en pop op efter 3 sekunder (`club-popup.js`). Den vises ikke for kunder, der er logget ind, har varer i kurven eller har lukket den inden for 7 dage.

Serveren vælger gevinsten ud fra vægtene i `wheel_prizes`, før hjulet bevæger sig; `wheel.js` viser kun resultatet. `wheel_spins` tillader ét spin pr. konto. En ny konto med samme e-mail får samme gevinst igen, og derfor gemmes en hash af e-mailen i 90 dage efter sletning. En gratis ret skal ligge i kurven.

Under *Customer club* i admin ændres vægte, minimumskøb, højeste rabat og gyldighed, og hjulet kan slås fra. Så får nye kunder i stedet 10 % (`WELCOME` i `club.py`). Kunder, der allerede har de 10 %, får ikke et spin oveni.

Rabatten trækkes fra maden før levering og gavekort. Serveren beregner den og kontrollerer, at hverken kontoen eller telefonnummeret har bestilt før. Gevinsten reserveres sammen med ordren, frigives ved annullering eller en demobetaling, der ikke er gennemført efter 15 minutter, og er brugt, når ordren er afhentet. Rabatter kan ikke bruges sammen med rigtig Stripe-betaling.

Ved afhentning giver en medlemsordre 1 point pr. 10.000 VND mad (efter rabat, uden levering), én gang pr. ordre (`points.py`, historik i `point_events`). 100 point kan veksles til 50.000 VND rabat. Saldoen kan ikke blive negativ.

Kunden kan frivilligt gemme dag og måned for sin fødselsdag (`birthday.py`). Fra 7 dage før til 7 dage efter lægges en gratis dessert på kontoen, højst én gang om året; datoen kan ændres én gang om året. Kontoen viser de seneste fem ordrer med *Order again*, som fylder kurven med det, der stadig findes på menuen. Har kunden flere gevinster, vælges én pr. ordre i kurven.

Nyhedsbrevet er frivilligt og koster ikke gevinsten. `consent_events` gemmer hvert ja og nej med den præcise tekst, sprog og tidspunkt. Admin skriver nyhedsbrevet under *Newsletter*; det går kun til kunder med et gyldigt ja og en bekræftet e-mail og lander i deres simulerede indbakke. Afmelding sker på kontoen eller via linket i mailen. /privacy beskriver, hvad der gemmes, og kunden kan hente sine data som JSON.

Streamlit Cloud fjerner cookies, så login gemmes i browserens `sessionStorage` og sendes i selve forespørgslen, fordi proxyen også fjerner appens egne headere. Kunden er logget ind, til fanen lukkes. Kunden kan slette sin konto; ordrerne beholdes uden kobling til den. I undervisningsdemoen slettes konti efter 90 dage uden aktivitet.

## Frivillig genbestilling

Ved checkout kan kunden vælge at huske sit navn. Først efter bekræftet bestilling gemmes navnet og en browserbundet kontrolværdi for telefonnummeret i SQLite. En tilfældig HttpOnly-cookie forbinder profilen med browseren. Profilen udløber efter 90 dage og kan fjernes under *Saved checkout details*. Navn og telefon på selve ordren bruges fortsat til ordrebehandling.

De 21 ekstra menupunkter bruger fotorealistiske ImageGen-illustrationer, gemt som individuelle WebP-filer i dish-photos. Gæsten henter billeder efter behov. Et retbillede, der uploades i admin, har forrang. Billedet til Arancini al ragù (`dish-photos/arancini.webp`) er den oprindelige illustration, hvor den forreste kugle viser et snit med ragùfyld fra et foto af Andy Li på Wikimedia Commons, frigivet som CC0: https://commons.wikimedia.org/wiki/File:Arancini_Al_Ragu%27_(half-eaten)_-_Giuseppes_2026-06-11.jpg
