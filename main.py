import os
from datetime import datetime

import logging
import pymongo
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
from flask_pymongo import PyMongo
from bson.objectid import ObjectId
from dotenv import load_dotenv
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash

# optional: enable debug logging
# logging.basicConfig(level=logging.DEBUG)


load_dotenv()

app = Flask(__name__)
app.config["MONGO_URI"] = os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017/notesDB")
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "supersecret")

mongo=PyMongo(app)
notes_col=mongo.db.notes
users_col = mongo.db.users

# Login manager
login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.init_app(app)

# Simple User wrapper for Flask-Login
class User(UserMixin):
    def __init__(self, user_doc):
        self.user_doc = user_doc
        self.id = str(user_doc["_id"])  # Flask-Login uses .id

    @property
    def username(self):
        return self.user_doc.get("username")

@login_manager.user_loader
def load_user(user_id):
    try:
        user_doc = users_col.find_one({"_id": ObjectId(user_id)})
    except Exception:
        return None
    if not user_doc:
        return None
    return User(user_doc)

# Helper: require ownership
def get_note_for_user(note_id, user_id):
    try:
        return notes_col.find_one({"_id": ObjectId(note_id), "owner_id": ObjectId(user_id)})
    except Exception:
        return None

# INDEX - requires login
@app.route("/", methods=["GET"])
@login_required
def index():
    q= request.args.get("q", "")

    base_filter = {"owner_id": ObjectId(current_user.get_id())}
    if q:
        search_filter={"$and":[
            base_filter,
            {"$or": [
                {"title": {"$regex":q, "$options": "i"}},
                {"content": {"$regex": q, "$options": "i"}}
            ]}
        ]}
    else:
        search_filter = base_filter

    notes = list(notes_col.find(search_filter).sort("created_at", -1))
    for n in notes:
        n['id']=str(n['_id'])
    return render_template("index.html", notes=notes, q=q)

# REGISTER
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username","").strip()
        password = request.form.get("password","")
        if not username or not password:
            flash("Please enter your username and password", "warning")
            return redirect(url_for("register"))
        if users_col.find_one({"username": username}):
            flash("Username already taken", "warning")
            return redirect(url_for("register"))
        pw_hash = generate_password_hash(password)
        res= users_col.insert_one({"username": username, "password_hash": pw_hash})
        users_doc= users_col.find_one({"_id": res.inserted_id})
        login_user(User(users_doc))
        flash("Registered & logged in", "success")
        return redirect(url_for("index"))
    return render_template("register.html")

# LOGIN
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username=request.form.get("username","").strip()
        password = request.form.get("password","")
        user_doc = users_col.find_one({"username": username})
        if not user_doc or not check_password_hash(user_doc["password_hash"], password):
            flash("Invalid credentials", "danger")
            return redirect(url_for("login"))
        login_user(User(user_doc))
        flash("Logged in", "success")
        return redirect(url_for("index"))
    return render_template("login.html")

#LOGOUT
@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("Logged out", "info")
    return redirect(url_for("login"))



# Home / list + search
# @app.route("/", methods=["GET"])
# def index():
#     q=request.args.get("q","")
#     search_filter={}
#     if q:
#         search_filter = {"$or": [
#             {"title": {"$regex": q, "$options": "i"}},
#             {"content": {"$regex": q, "$options": "i"}}
#         ]}
#     notes= list(notes_col.find(search_filter).sort("created_at", -1))
#     # convert ObjectId to string in templates
#     for n in notes:
#         n['id'] = str(n['_id'])
#     return render_template("index.html", notes=notes, q=q)

#Create
@app.route("/notes", methods=["POST"])
@login_required
def create_note():
    data=request.form
    title = data.get("title", "Untitled").strip()
    content = data.get("content", "").strip()
    if not title and not content:
        flash("Please provide a title or content", "warning")
        return redirect(url_for("index"))
    note = {
        "title": title,
        "content": content,
        "created_at": datetime.utcnow(),
        "owner_id": ObjectId(current_user.get_id())
    }

    try:
        res = notes_col.insert_one(note)
        app.logger.debug("Inserted note id=%s for owner=%s", res.inserted_id, current_user.get_id())
        flash("Note created", "success")
    except Exception as e:
        app.logger.exception("Error inserting note")
        flash("Failed to create note", "danger")

    # redirect to index (no query param so it won't hide results)
    return redirect(url_for("index"))


# Get single note (for edit page)
# @app.route("/notes/<id>/edit", methods=["GET"])
# @login_required
# def edit_note(id):
#     note =notes_col.find_one({"_id": ObjectId(id)})
#     if not note:
#         flash("Note not found", "danger")
#         return redirect(url_for("index"))
#     note['id']=str(note['_id'])
#     return render_template("edit.html", note=note)

# EDIT PAGE (GET)
@app.route("/notes/<id>/edit", methods=["GET"])
@login_required
def edit_note(id):
    note = get_note_for_user(id, current_user.get_id())
    if not note:
        flash("Note not found or permission denied", "danger")
        return redirect(url_for("index"))
    note['id'] = str(note['_id'])
    return render_template("edit.html", note=note)


# Update NOTE (POST)
@app.route("/notes/<id>", methods=["POST"])
@login_required
def update_note(id):
    data = request.form
    title = data.get("title", "").strip()
    content = data.get("content", "").strip()
    res = notes_col.update_one(
        {"_id": ObjectId(id), "owner_id": ObjectId(current_user.get_id())},
        {"$set": {"title": title, "content": content}}
    )
    if res.matched_count == 0:
        flash("Note not found or permission denied", "danger")
    else:
        flash("Note updated", "success")
    return redirect(url_for("index"))

# Delete
@app.route("/notes/<id>/delete", methods=["POST"])
@login_required
def delete_note(id):
    res = notes_col.delete_one({"_id": ObjectId(id), "owner_id": ObjectId(current_user.get_id())})
    if res.deleted_count == 1:
        flash("Note deleted", "info")
    else:
        flash("Note not found or permission denied", "danger")
    return redirect(url_for("index"))

# API: return user's notes as JSON (authenticated)
@app.route("/api/notes", methods=["GET"])
@login_required
def api_notes():
    notes = list(notes_col.find({"owner_id": ObjectId(current_user.get_id())}).sort("created_at", -1))
    out = []
    for n in notes:
        out.append({
            "id": str(n['_id']),
            "title": n.get('title', ''),
            "content": n.get('content', ''),
            "created_at": n.get('created_at').isoformat() if n.get('created_at') else None
        })
        return jsonify(out)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)),
            debug=(os.environ.get("FLASK_ENV") == "development"))