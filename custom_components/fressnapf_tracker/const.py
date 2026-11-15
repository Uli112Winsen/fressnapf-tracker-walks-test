"""Constants for the Fressnapf Tracker integration."""

from datetime import date

DOMAIN = "fressnapf_tracker"
CONF_CUSTOMER_ID = "customer_id"
CONF_PHONE_NUMBER = "phone_number"
CONF_SMS_CODE = "sms_code"
CONF_USER_ID = "user_id"

# Fressnapf stellt den Dienst (App und Support) zum 31.12.2027 ein; Abos lassen sich laut
# Fressnapf nicht mehr verlängern. Quelle: tracker.fressnapf.de/help-center/own/activation/servicedauer/
SERVICE_END = date(2027, 12, 31)

# Spaziergänge (Strecke und Zeit); Werte aus der It's-my-dog-Integration übernommen
EVENT_WALK_STARTED = f"{DOMAIN}_walk_started"
EVENT_WALK_ENDED = f"{DOMAIN}_walk_ended"
STORAGE_VERSION = 1
STORAGE_KEY_PREFIX = f"{DOMAIN}.walks_"

# Die Fressnapf-Schnittstelle liefert nur die letzte Position und keinen Live-Modus:
# Punkte treffen deutlich seltener ein als bei It's my dog, daher größere Lücke erlaubt.
TRACK_MAX_GAP = 600  # s; größere Lücke zwischen Punkten = neuer Abschnitt, nichts addieren
TRACK_MAX_SPEED = 9.0  # m/s (Mittel zwischen zwei Punkten); schnellere Sprünge gelten als GPS-Ausreißer
TRACK_MOVE_START = 25.0  # m; erst ab dieser Entfernung vom Startpunkt gilt der Tracker als unterwegs
TRACK_FUTURE_TOLERANCE = 30  # s; Punkte weiter in der Zukunft werden ignoriert
TRACK_MAX_ACCURACY = 20.0  # m; ungenauere Punkte werden nicht verwendet
TRACK_WALK_MIN_DISTANCE = 100.0  # m; ab dieser Entfernung vom Start gilt Bewegung als Spaziergang
TRACK_WALK_MIN_TIME = 180  # s; oder ab dieser Dauer in Bewegung
TRACK_STILL_WINDOW = 60  # s; ohne Erreichen der Schwelle wird der Startpunkt neu gesetzt (Rauschen)
TRACK_WALK_END_WINDOW = 600  # s; bestätigter Spaziergang endet erst nach so langem Stillstand (Pausen, Heimweg)

# Abfrage: schneller, solange der Tracker wach ist
SCAN_INTERVAL_IDLE = 60  # s
SCAN_INTERVAL_ACTIVE = 20  # s
SAMPLE_BUFFER = 300  # Eintreffzeiten der letzten Positionen für die Diagnose
