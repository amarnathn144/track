import os

DB_PATH = os.getenv("DB_PATH", "tracker.db")
SECRET_KEY = os.getenv("SECRET_KEY", "change-me-in-production")
API_KEY = os.getenv("API_KEY", "")
