from flask import Flask, render_template, request, jsonify
from functools import wraps
import db
import config

app = Flask(__name__)
app.secret_key = config.SECRET_KEY


def require_api_key(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not config.API_KEY:
            return f(*args, **kwargs)
        key = request.headers.get("X-API-Key") or request.args.get("api_key")
        if key != config.API_KEY:
            return jsonify({"error": "Unauthorized"}), 401
        return f(*args, **kwargs)
    return decorated


def create_app():
    db.init_db()
    return app


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/products", methods=["GET"])
def api_get_products():
    return jsonify(db.get_all_products())


@app.route("/api/products", methods=["POST"])
def api_add_product():
    data = request.get_json()
    url = (data.get("url") or "").strip()
    name = (data.get("name") or "").strip()
    target_pct = data.get("target_pct")

    if not url:
        return jsonify({"error": "URL is required"}), 400

    product_id = db.add_product(url, name or url[:80], target_pct)
    return jsonify(db.get_product(product_id)), 201


@app.route("/api/products/<int:pid>", methods=["PATCH"])
def api_update_product(pid):
    data = request.get_json()
    if "price" in data:
        db.update_product_price(pid, data["price"], data.get("currency", "₹"))
        db.add_price_history(pid, data["price"])
    if "alerted" in data:
        db.set_alerted(pid, data["alerted"])
    if "url" in data or "target_pct" in data or "name" in data:
        db.update_product_fields(pid, data)
    return jsonify(db.get_product(pid))


@app.route("/api/products/<int:pid>", methods=["DELETE"])
def api_delete_product(pid):
    db.delete_product(pid)
    return jsonify({"ok": True})


@app.route("/api/products/<int:pid>/history", methods=["GET"])
def api_price_history(pid):
    return jsonify(db.get_price_history(pid))


@app.route("/api/update-prices", methods=["POST"])
@require_api_key
def api_update_prices():
    """
    Called by check_prices.py after scraping.
    Expects: { "results": [ { "id": 1, "price": 564.0, "currency": "₹", "name": "...", "alerted": false }, ... ] }
    """
    data = request.get_json()
    results = data.get("results", [])
    updated = []

    for r in results:
        pid = r.get("id")
        price = r.get("price")
        if not pid or price is None:
            continue
        currency = r.get("currency", "₹")
        db.update_product_price(pid, price, currency)
        db.add_price_history(pid, price)
        if r.get("name"):
            db.update_product_name(pid, r["name"])
        if "alerted" in r:
            db.set_alerted(pid, r["alerted"])
        updated.append(db.get_product(pid))

    return jsonify({"ok": True, "updated": len(updated), "products": updated})


if __name__ == "__main__":
    create_app()
    app.run(debug=True, host="0.0.0.0", port=5000)
