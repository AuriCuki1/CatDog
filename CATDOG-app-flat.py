import os, re, sqlite3, secrets, shutil, mimetypes, random
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from markupsafe import Markup, escape
import markdown as md
import bleach
from flask import Flask, render_template, request, redirect, url_for, flash, abort, send_from_directory, make_response
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from PIL import Image

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"; UPLOADS = BASE / "uploads"; BACKUPS = BASE / "backups"
for p in (DATA, UPLOADS, BACKUPS): p.mkdir(exist_ok=True)
DB = DATA / "catdog.sqlite3"
ALLOWED = {"png","jpg","jpeg","gif","webp","pdf","txt","odt","docx"}
ROLES = ["visitor","user","moderator","administrator","bureaucrat"]
app = Flask(__name__, template_folder=str(BASE), static_folder=None)
# Serve root-level CSS, JavaScript and image assets without a /static directory.
# Only simple filenames and safe asset extensions are allowed.
@app.route("/static/<path:filename>", endpoint="static")
def serve_root_asset(filename):
    asset = Path(filename)
    if asset.name != filename or asset.suffix.lower() not in {
        ".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico"
    }:
        abort(404)
    return send_from_directory(BASE, filename)

app.config.update(SECRET_KEY=os.environ.get("CATDOG_SECRET_KEY") or secrets.token_hex(32),
                  MAX_CONTENT_LENGTH=8*1024*1024, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax")
CSRFProtect(app)
login = LoginManager(app); login.login_view = "login_view"
def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def db():
    con=sqlite3.connect(DB); con.row_factory=sqlite3.Row; con.execute("PRAGMA foreign_keys=ON"); return con
def init_db():
    con=db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE, password TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user', is_owner INTEGER NOT NULL DEFAULT 0, bio TEXT DEFAULT '', avatar TEXT DEFAULT '', theme TEXT DEFAULT 'light', accent TEXT DEFAULT '#2877b8', created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS articles(id INTEGER PRIMARY KEY, title TEXT UNIQUE COLLATE NOCASE, slug TEXT UNIQUE, body TEXT NOT NULL, summary TEXT DEFAULT '', author_id INTEGER, created TEXT, updated TEXT, views INTEGER DEFAULT 0, FOREIGN KEY(author_id) REFERENCES users(id));
    CREATE TABLE IF NOT EXISTS revisions(id INTEGER PRIMARY KEY, article_id INTEGER NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, summary TEXT, editor_id INTEGER, created TEXT, FOREIGN KEY(article_id) REFERENCES articles(id), FOREIGN KEY(editor_id) REFERENCES users(id));
    CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE);
    CREATE TABLE IF NOT EXISTS article_categories(article_id INTEGER, category_id INTEGER, PRIMARY KEY(article_id,category_id), FOREIGN KEY(article_id) REFERENCES articles(id) ON DELETE CASCADE, FOREIGN KEY(category_id) REFERENCES categories(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS uploads(id INTEGER PRIMARY KEY, filename TEXT, stored TEXT UNIQUE, description TEXT, uploader_id INTEGER, created TEXT);
    CREATE TABLE IF NOT EXISTS discussions(id INTEGER PRIMARY KEY, article_id INTEGER, user_id INTEGER, message TEXT, created TEXT, FOREIGN KEY(article_id) REFERENCES articles(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS watchlists(user_id INTEGER, article_id INTEGER, PRIMARY KEY(user_id,article_id));
    CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY, user_id INTEGER, message TEXT, href TEXT, seen INTEGER DEFAULT 0, created TEXT);
    CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, article_id INTEGER, reporter_id INTEGER, reason TEXT, status TEXT DEFAULT 'open', created TEXT);
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS wikis(
      id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL, title TEXT NOT NULL,
      slug TEXT UNIQUE NOT NULL, description TEXT DEFAULT '', thumbnail TEXT DEFAULT '',
      created TEXT NOT NULL, updated TEXT NOT NULL,
      FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE
    );
    CREATE TABLE IF NOT EXISTS wiki_pages(
      id INTEGER PRIMARY KEY, wiki_id INTEGER NOT NULL, title TEXT NOT NULL,
      slug TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', created TEXT NOT NULL,
      updated TEXT NOT NULL, UNIQUE(wiki_id,slug),
      FOREIGN KEY(wiki_id) REFERENCES wikis(id) ON DELETE CASCADE
    );
    CREATE TABLE IF NOT EXISTS wiki_images(
      id INTEGER PRIMARY KEY, wiki_id INTEGER NOT NULL, filename TEXT NOT NULL,
      stored TEXT UNIQUE NOT NULL, created TEXT NOT NULL,
      FOREIGN KEY(wiki_id) REFERENCES wikis(id) ON DELETE CASCADE
    );
    """)
    # Upgrade existing CATDOG databases safely.
    columns={r[1] for r in con.execute("PRAGMA table_info(users)")}
    if "is_owner" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN is_owner INTEGER NOT NULL DEFAULT 0")
    # The account named "test" is the designated site owner. Promote it on startup
    # if it already exists; it cannot be demoted through the admin interface.
    con.execute("UPDATE users SET is_owner=0 WHERE username!='test' COLLATE NOCASE")
    con.execute("UPDATE users SET is_owner=1, role='bureaucrat' WHERE username='test' COLLATE NOCASE")
    con.commit()
    if not con.execute("SELECT 1 FROM articles LIMIT 1").fetchone():
        stamp=now()
        samples=[("Welcome to CATDOG","Welcome to **CATDOG**, a community-built knowledge base. Create an account to start writing.\\n\\n## Getting started\\n- Create an article with the red link or the search bar.\\n- Use Markdown for headings, links, tables and code.\\n- Discuss improvements on an article's talk page.\\n\\n[[Special:RecentChanges]] · [[Special:AllPages]]","The CATDOG welcome page"),("Community portal","Welcome to the CATDOG community portal. Coordinate projects, improve articles, and help new contributors.\\n\\n## Community guidelines\\nBe constructive, cite reliable sources, and explain substantial edits.","Community hub")]
        for title,body,summary in samples:
            slug=slugify(title); con.execute("INSERT INTO articles(title,slug,body,summary,created,updated) VALUES(?,?,?,?,?,?)",(title,slug,body,summary,stamp,stamp))
    con.commit(); con.close()
def slugify(s): return re.sub(r"-+","-",re.sub(r"[^a-z0-9]+","-",s.lower())).strip("-") or secrets.token_hex(4)
init_db()
class User(UserMixin):
    def __init__(self,row): self.id=row["id"]; self.username=row["username"]; self.role=row["role"]; self.is_owner=bool(row["is_owner"]); self.bio=row["bio"]; self.avatar=row["avatar"]; self.theme=row["theme"]; self.accent=row["accent"]
    @property
    def is_admin(self): return self.role in ("administrator","bureaucrat")
@login.user_loader
def load_user(uid):
    con=db(); row=con.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone(); con.close(); return User(row) if row else None
def role_required(*roles):
    def deco(fn):
        @wraps(fn)
        def wrapped(*a,**kw):
            if not current_user.is_authenticated or current_user.role not in roles: abort(403)
            return fn(*a,**kw)
        return wrapped
    return deco
def can_edit(): return current_user.is_authenticated and current_user.role in ("user","moderator","administrator","bureaucrat")
def get_article(slug):
    con=db(); a=con.execute("SELECT a.*,u.username author FROM articles a LEFT JOIN users u ON u.id=a.author_id WHERE slug=?",(slug,)).fetchone()
    if a:
        a=dict(a); a["categories"]=[r["name"] for r in con.execute("SELECT c.name FROM categories c JOIN article_categories ac ON ac.category_id=c.id WHERE ac.article_id=?",(a["id"],))]
    con.close(); return a
def render_wiki(source):
    # Disable raw HTML, then sanitize generated markup.
    html=md.markdown(source or "", extensions=["tables","fenced_code","toc","sane_lists"], output_format="html5")
    html=re.sub(r'\[\[([^\]|]+)\|([^\]]+)\]\]',lambda m:f'<a href="/wiki/{slugify(m.group(1))}">{escape(m.group(2))}</a>',html)
    html=re.sub(r'\[\[([^\]]+)\]\]',lambda m:f'<a href="/wiki/{slugify(m.group(1))}">{escape(m.group(1))}</a>',html)
    allowed_tags=bleach.sanitizer.ALLOWED_TAGS.union({"p","h1","h2","h3","h4","table","thead","tbody","tr","th","td","pre","code","hr","img","span","div","blockquote","ul","ol","li"})
    allowed_attrs={"a":["href","title"],"img":["src","alt","title"],"code":["class"],"th":["align"],"td":["align"]}
    return Markup(bleach.clean(html,tags=allowed_tags,attributes=allowed_attrs,protocols={"http","https","mailto"},strip=True))
@app.context_processor
def inject():
    con=db(); cats=[r["name"] for r in con.execute("SELECT name FROM categories ORDER BY name LIMIT 20")]
    unread=con.execute("SELECT COUNT(*) n FROM notifications WHERE user_id=? AND seen=0",(current_user.id,)).fetchone()["n"] if current_user.is_authenticated else 0
    con.close(); return {"sidebar_categories":cats,"unread":unread,"render_wiki":render_wiki}
@app.after_request
def headers(resp):
    resp.headers["X-Content-Type-Options"]="nosniff"; resp.headers["X-Frame-Options"]="SAMEORIGIN"; resp.headers["Referrer-Policy"]="strict-origin-when-cross-origin"
    resp.headers["Content-Security-Policy"]="default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline';"
    return resp
@app.route("/")
def home():
    con=db(); featured=con.execute("SELECT a.*,u.username author FROM articles a LEFT JOIN users u ON u.id=a.author_id ORDER BY a.views DESC,a.updated DESC LIMIT 5").fetchall()
    recent=con.execute("SELECT r.*,a.slug,a.title,u.username FROM revisions r JOIN articles a ON a.id=r.article_id LEFT JOIN users u ON u.id=r.editor_id ORDER BY r.id DESC LIMIT 8").fetchall()
    stats={"articles":con.execute("SELECT COUNT(*) n FROM articles").fetchone()["n"],"users":con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"],"edits":con.execute("SELECT COUNT(*) n FROM revisions").fetchone()["n"]}
    con.close(); return render_template("home.html",featured=featured,recent=recent,stats=stats)
@app.route("/wiki/<slug>")
def article(slug):
    con=db(); a=con.execute("SELECT a.*,u.username author FROM articles a LEFT JOIN users u ON u.id=a.author_id WHERE slug=?",(slug,)).fetchone()
    if not a: con.close(); return render_template("missing.html",title=slug.replace("-"," ").title()),404
    con.execute("UPDATE articles SET views=views+1 WHERE id=?",(a["id"],))
    cats=con.execute("SELECT c.name FROM categories c JOIN article_categories ac ON ac.category_id=c.id WHERE ac.article_id=?",(a["id"],)).fetchall()
    watched=bool(current_user.is_authenticated and con.execute("SELECT 1 FROM watchlists WHERE user_id=? AND article_id=?",(current_user.id,a["id"])).fetchone())
    talk=con.execute("SELECT d.*,u.username FROM discussions d LEFT JOIN users u ON u.id=d.user_id WHERE article_id=? ORDER BY d.id DESC LIMIT 8",(a["id"],)).fetchall()
    con.commit(); con.close(); return render_template("article.html",a=a,categories=cats,watched=watched,talk=talk)
@app.route("/create",methods=["GET","POST"])
@login_required
def create():
    if not can_edit(): abort(403)
    if request.method=="POST":
        title=request.form.get("title","").strip()[:120]; body=request.form.get("body",""); summary=request.form.get("summary","")[:250]
        if len(title)<2 or len(body)>100000: flash("Enter a title and keep article text under 100,000 characters.","error")
        else:
            con=db()
            if con.execute("SELECT 1 FROM articles WHERE title=?",(title,)).fetchone(): flash("An article with that title already exists.","error")
            else:
                stamp=now(); slug=slugify(title); cur=con.execute("INSERT INTO articles(title,slug,body,summary,author_id,created,updated) VALUES(?,?,?,?,?,?,?)",(title,slug,body,summary,current_user.id,stamp,stamp))
                con.execute("INSERT INTO revisions(article_id,title,body,summary,editor_id,created) VALUES(?,?,?,?,?,?)",(cur.lastrowid,title,body,summary,current_user.id,stamp)); set_categories(con,cur.lastrowid,request.form.get("categories",""))
                con.commit(); con.close(); flash("Article created."); return redirect(url_for("article",slug=slug))
            con.close()
    return render_template("editor.html",a=None)
def set_categories(con,aid,value):
    con.execute("DELETE FROM article_categories WHERE article_id=?",(aid,))
    for name in dict.fromkeys(x.strip()[:60] for x in value.split(",") if x.strip()):
        con.execute("INSERT OR IGNORE INTO categories(name) VALUES(?)",(name,))
        cid=con.execute("SELECT id FROM categories WHERE name=?",(name,)).fetchone()["id"]
        con.execute("INSERT OR IGNORE INTO article_categories VALUES(?,?)",(aid,cid))
@app.route("/wiki/<slug>/edit",methods=["GET","POST"])
@login_required
def edit(slug):
    if not can_edit(): abort(403)
    a=get_article(slug)
    if not a: abort(404)
    if request.method=="POST":
        title=request.form.get("title","").strip()[:120]; body=request.form.get("body",""); summary=request.form.get("summary","")[:250]
        if not title or len(body)>100000: flash("Invalid title or article too long.","error")
        else:
            con=db(); stamp=now()
            try:
                con.execute("UPDATE articles SET title=?,slug=?,body=?,summary=?,updated=? WHERE id=?",(title,slugify(title),body,summary,stamp,a["id"]))
                con.execute("INSERT INTO revisions(article_id,title,body,summary,editor_id,created) VALUES(?,?,?,?,?,?)",(a["id"],title,body,summary,current_user.id,stamp))
                set_categories(con,a["id"],request.form.get("categories","")); con.commit()
                watchers=con.execute("SELECT user_id FROM watchlists WHERE article_id=? AND user_id!=?",(a["id"],current_user.id)).fetchall()
                for u in watchers: con.execute("INSERT INTO notifications(user_id,message,href,created) VALUES(?,?,?,?)",(u["user_id"],f'{title} was edited',url_for("article",slug=slugify(title)),stamp))
                con.commit(); con.close(); flash("Changes saved."); return redirect(url_for("article",slug=slugify(title)))
            except sqlite3.IntegrityError: con.rollback(); con.close(); flash("That title is already in use.","error")
    return render_template("editor.html",a=a)
@app.route("/wiki/<slug>/delete",methods=["POST"])
@role_required("moderator","administrator","bureaucrat")
def delete_article(slug):
    con=db(); a=con.execute("SELECT id FROM articles WHERE slug=?",(slug,)).fetchone()
    if a: con.execute("DELETE FROM articles WHERE id=?",(a["id"],)); con.commit(); flash("Article deleted.")
    con.close(); return redirect(url_for("home"))
@app.route("/wiki/<slug>/history")
def history(slug):
    con=db(); a=con.execute("SELECT * FROM articles WHERE slug=?",(slug,)).fetchone()
    if not a: con.close(); abort(404)
    rows=con.execute("SELECT r.*,u.username FROM revisions r LEFT JOIN users u ON u.id=r.editor_id WHERE article_id=? ORDER BY r.id DESC",(a["id"],)).fetchall(); con.close()
    return render_template("history.html",a=a,rows=rows)
@app.route("/revision/<int:rid>/restore",methods=["POST"])
@login_required
def restore(rid):
    if not can_edit(): abort(403)
    con=db(); r=con.execute("SELECT r.*,a.slug FROM revisions r JOIN articles a ON a.id=r.article_id WHERE r.id=?",(rid,)).fetchone()
    if not r: con.close(); abort(404)
    stamp=now(); con.execute("UPDATE articles SET title=?,body=?,summary=?,updated=? WHERE id=?",(r["title"],r["body"],"Restored revision",stamp,r["article_id"]))
    con.execute("INSERT INTO revisions(article_id,title,body,summary,editor_id,created) VALUES(?,?,?,?,?,?)",(r["article_id"],r["title"],r["body"],f"Restored revision #{rid}",current_user.id,stamp))
    con.commit(); slug=con.execute("SELECT slug FROM articles WHERE id=?",(r["article_id"],)).fetchone()["slug"]; con.close(); flash("Revision restored."); return redirect(url_for("article",slug=slug))
@app.route("/search")
def search():
    q=request.args.get("q","").strip()[:100]; con=db()
    if q:
        like="%"+q.replace("%","")+"%"
        rows=con.execute("SELECT a.*,snippet(fts,1,'<mark>','</mark>','…',12) snippet FROM articles a JOIN article_search fts ON fts.rowid=a.id WHERE article_search MATCH ? LIMIT 50",(q.replace('"',' ')+"*",)).fetchall() if fts_available(con) else con.execute("SELECT a.*,substr(a.body,1,240) snippet FROM articles a WHERE a.title LIKE ? OR a.body LIKE ? ORDER BY a.updated DESC LIMIT 50",(like,like)).fetchall()
    else: rows=[]
    con.close(); return render_template("search.html",q=q,rows=rows)
def fts_available(con):
    try: con.execute("SELECT 1 FROM article_search LIMIT 1"); return True
    except sqlite3.OperationalError: return False
@app.route("/special/<name>")
def special(name):
    con=db(); data={}
    if name=="RecentChanges": data["rows"]=con.execute("SELECT r.*,a.slug,u.username FROM revisions r JOIN articles a ON a.id=r.article_id LEFT JOIN users u ON u.id=r.editor_id ORDER BY r.id DESC LIMIT 100").fetchall()
    elif name=="AllPages": data["rows"]=con.execute("SELECT * FROM articles ORDER BY title").fetchall()
    elif name=="Categories": data["rows"]=con.execute("SELECT c.name,COUNT(ac.article_id) count FROM categories c LEFT JOIN article_categories ac ON ac.category_id=c.id GROUP BY c.id ORDER BY c.name").fetchall()
    elif name=="Statistics": data["stats"]=[("Articles",con.execute("SELECT COUNT(*) n FROM articles").fetchone()["n"]),("Users",con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]),("Revisions",con.execute("SELECT COUNT(*) n FROM revisions").fetchone()["n"]),("Uploads",con.execute("SELECT COUNT(*) n FROM uploads").fetchone()["n"])]
    elif name=="UserList": data["rows"]=con.execute("SELECT username,role,created FROM users ORDER BY username").fetchall()
    elif name=="Random":
        row=con.execute("SELECT slug FROM articles ORDER BY RANDOM() LIMIT 1").fetchone(); con.close(); return redirect(url_for("article",slug=row["slug"])) if row else redirect(url_for("home"))
    elif name=="Upload":
        con.close(); return redirect(url_for("upload"))
    elif name=="Admin":
        con.close(); return redirect(url_for("admin"))
    else: con.close(); abort(404)
    con.close(); return render_template("special.html",name=name,data=data)
# --- User-created public wikis. Each project is isolated by its owner_id. ---
def wiki_owner(wiki):
    return current_user.is_authenticated and current_user.id == wiki["owner_id"]

def get_public_wiki(slug):
    con=db()
    row=con.execute("SELECT w.*,u.username owner_name FROM wikis w JOIN users u ON u.id=w.owner_id WHERE w.slug=?",(slug,)).fetchone()
    con.close()
    return row

@app.route("/wikis")
def wiki_directory():
    con=db()
    rows=con.execute("SELECT w.*,u.username owner_name,(SELECT COUNT(*) FROM wiki_pages p WHERE p.wiki_id=w.id) page_count FROM wikis w JOIN users u ON u.id=w.owner_id ORDER BY w.updated DESC").fetchall()
    con.close()
    return render_template("wikis.html",wikis=rows)

@app.route("/wikis/create",methods=["GET","POST"])
@login_required
def wiki_create():
    if request.method=="POST":
        title=request.form.get("title","").strip()[:80]
        description=request.form.get("description","").strip()[:500]
        slug=slugify(request.form.get("slug","").strip() or title)
        if len(title)<2:
            flash("Give your wiki a title of at least two characters.","error")
        else:
            con=db()
            try:
                stamp=now()
                cur=con.execute("INSERT INTO wikis(owner_id,title,slug,description,created,updated) VALUES(?,?,?,?,?,?)",(current_user.id,title,slug,description,stamp,stamp))
                con.execute("INSERT INTO wiki_pages(wiki_id,title,slug,body,created,updated) VALUES(?,?,?,?,?,?)",(cur.lastrowid,"Home","home",f"# {title}\n\nWelcome to {title}!",stamp,stamp))
                con.commit(); con.close()
                return redirect(url_for("public_wiki",slug=slug))
            except sqlite3.IntegrityError:
                con.close(); flash("That wiki address is already taken. Choose another.","error")
    return render_template("wiki_create.html")

@app.route("/w/<slug>")
def public_wiki(slug):
    wiki=get_public_wiki(slug)
    if not wiki: abort(404)
    con=db()
    pages=con.execute("SELECT * FROM wiki_pages WHERE wiki_id=? ORDER BY title COLLATE NOCASE",(wiki["id"],)).fetchall()
    images=con.execute("SELECT * FROM wiki_images WHERE wiki_id=? ORDER BY id DESC",(wiki["id"],)).fetchall()
    page=con.execute("SELECT * FROM wiki_pages WHERE wiki_id=? AND slug='home'",(wiki["id"],)).fetchone()
    con.close()
    return render_template("public_wiki.html",wiki=wiki,pages=pages,images=images,page=page)

@app.route("/w/<slug>/page/<page_slug>")
def public_wiki_page(slug,page_slug):
    wiki=get_public_wiki(slug)
    if not wiki: abort(404)
    con=db()
    pages=con.execute("SELECT * FROM wiki_pages WHERE wiki_id=? ORDER BY title COLLATE NOCASE",(wiki["id"],)).fetchall()
    page=con.execute("SELECT * FROM wiki_pages WHERE wiki_id=? AND slug=?",(wiki["id"],page_slug)).fetchone()
    images=con.execute("SELECT * FROM wiki_images WHERE wiki_id=? ORDER BY id DESC",(wiki["id"],)).fetchall()
    con.close()
    if not page: abort(404)
    return render_template("public_wiki.html",wiki=wiki,pages=pages,images=images,page=page)

@app.route("/w/<slug>/manage",methods=["GET","POST"])
@login_required
def wiki_manage(slug):
    wiki=get_public_wiki(slug)
    if not wiki: abort(404)
    if not wiki_owner(wiki): abort(403)
    if request.method=="POST":
        title=request.form.get("title","").strip()[:80]
        description=request.form.get("description","").strip()[:500]
        if len(title)<2:
            flash("Wiki title is too short.","error")
        else:
            con=db(); con.execute("UPDATE wikis SET title=?,description=?,updated=? WHERE id=?",(title,description,now(),wiki["id"])); con.commit(); con.close()
            flash("Wiki settings saved.")
            return redirect(url_for("public_wiki",slug=slug))
    con=db(); pages=con.execute("SELECT * FROM wiki_pages WHERE wiki_id=? ORDER BY title",(wiki["id"],)).fetchall(); images=con.execute("SELECT * FROM wiki_images WHERE wiki_id=? ORDER BY id DESC",(wiki["id"],)).fetchall(); con.close()
    return render_template("wiki_manage.html",wiki=wiki,pages=pages,images=images)

@app.route("/w/<slug>/page/new",methods=["GET","POST"])
@login_required
def wiki_page_new(slug):
    wiki=get_public_wiki(slug)
    if not wiki: abort(404)
    if not wiki_owner(wiki): abort(403)
    if request.method=="POST":
        title=request.form.get("title","").strip()[:100]; body=request.form.get("body","")
        page_slug=slugify(title)
        if len(title)<2 or len(body)>100000:
            flash("Enter a title and keep page text under 100,000 characters.","error")
        else:
            con=db()
            try:
                stamp=now(); con.execute("INSERT INTO wiki_pages(wiki_id,title,slug,body,created,updated) VALUES(?,?,?,?,?,?)",(wiki["id"],title,page_slug,body,stamp,stamp)); con.execute("UPDATE wikis SET updated=? WHERE id=?",(stamp,wiki["id"])); con.commit(); con.close()
                return redirect(url_for("public_wiki_page",slug=slug,page_slug=page_slug))
            except sqlite3.IntegrityError:
                con.close(); flash("A page with that title already exists.","error")
    return render_template("wiki_page_edit.html",wiki=wiki,page=None)

@app.route("/w/<slug>/page/<page_slug>/edit",methods=["GET","POST"])
@login_required
def wiki_page_edit(slug,page_slug):
    wiki=get_public_wiki(slug)
    if not wiki: abort(404)
    if not wiki_owner(wiki): abort(403)
    con=db(); page=con.execute("SELECT * FROM wiki_pages WHERE wiki_id=? AND slug=?",(wiki["id"],page_slug)).fetchone(); con.close()
    if not page: abort(404)
    if request.method=="POST":
        title=request.form.get("title","").strip()[:100]; body=request.form.get("body","")
        if len(title)<2 or len(body)>100000:
            flash("Enter a title and keep page text under 100,000 characters.","error")
        else:
            new_slug=page_slug if page_slug=="home" else slugify(title)
            con=db()
            try:
                con.execute("UPDATE wiki_pages SET title=?,slug=?,body=?,updated=? WHERE id=?",(title,new_slug,body,now(),page["id"]))
                con.execute("UPDATE wikis SET updated=? WHERE id=?",(now(),wiki["id"]))
                con.commit(); con.close()
                return redirect(url_for("public_wiki_page",slug=slug,page_slug=new_slug))
            except sqlite3.IntegrityError:
                con.close(); flash("A page with that title already exists.","error")
    return render_template("wiki_page_edit.html",wiki=wiki,page=page)

@app.route("/w/<slug>/page/<page_slug>/delete",methods=["POST"])
@login_required
def wiki_page_delete(slug,page_slug):
    wiki=get_public_wiki(slug)
    if not wiki: abort(404)
    if not wiki_owner(wiki): abort(403)
    if page_slug=="home": abort(403)
    con=db(); con.execute("DELETE FROM wiki_pages WHERE wiki_id=? AND slug=?",(wiki["id"],page_slug)); con.execute("UPDATE wikis SET updated=? WHERE id=?",(now(),wiki["id"])); con.commit(); con.close()
    flash("Page deleted.")
    return redirect(url_for("wiki_manage",slug=slug))

@app.route("/w/<slug>/upload",methods=["POST"])
@login_required
def wiki_upload(slug):
    wiki=get_public_wiki(slug)
    if not wiki: abort(404)
    if not wiki_owner(wiki): abort(403)
    f=request.files.get("image")
    if not f or not f.filename:
        flash("Choose an image first.","error")
    else:
        ext=Path(secure_filename(f.filename)).suffix.lower().lstrip(".")
        if ext not in {"png","jpg","jpeg","gif","webp"}:
            flash("Only PNG, JPG, GIF and WEBP images are allowed.","error")
        else:
            stored=secrets.token_hex(16)+"."+ext
            path=UPLOADS/stored; f.save(path)
            try:
                with Image.open(path) as im: im.verify()
            except Exception:
                path.unlink(missing_ok=True); flash("That image file is invalid.","error")
                return redirect(url_for("wiki_manage",slug=slug))
            con=db(); con.execute("INSERT INTO wiki_images(wiki_id,filename,stored,created) VALUES(?,?,?,?)",(wiki["id"],secure_filename(f.filename)[:120],stored,now())); con.commit(); con.close()
            flash("Image uploaded. Use its image address in your wiki page.")
    return redirect(url_for("wiki_manage",slug=slug))

@app.route("/w/<slug>/thumbnail",methods=["POST"])
@login_required
def wiki_thumbnail(slug):
    wiki=get_public_wiki(slug)
    if not wiki: abort(404)
    if not wiki_owner(wiki): abort(403)
    f=request.files.get("thumbnail")
    if not f or not f.filename:
        flash("Choose a thumbnail image.","error")
    else:
        ext=Path(secure_filename(f.filename)).suffix.lower().lstrip(".")
        if ext not in {"png","jpg","jpeg","gif","webp"}:
            flash("Only PNG, JPG, GIF and WEBP images are allowed.","error")
        else:
            stored=secrets.token_hex(16)+"."+ext; path=UPLOADS/stored; f.save(path)
            try:
                with Image.open(path) as im: im.verify()
            except Exception:
                path.unlink(missing_ok=True); flash("That image file is invalid.","error")
                return redirect(url_for("wiki_manage",slug=slug))
            con=db(); con.execute("UPDATE wikis SET thumbnail=?,updated=? WHERE id=?",(stored,now(),wiki["id"])); con.commit(); con.close()
            flash("Thumbnail updated.")
    return redirect(url_for("wiki_manage",slug=slug))

@app.route("/w/<slug>/delete",methods=["POST"])
@login_required
def wiki_delete(slug):
    wiki=get_public_wiki(slug)
    if not wiki: abort(404)
    if not wiki_owner(wiki): abort(403)
    con=db(); files=con.execute("SELECT stored FROM wiki_images WHERE wiki_id=?",(wiki["id"],)).fetchall()
    if wiki["thumbnail"]: files=list(files)+[{"stored":wiki["thumbnail"]}]
    con.execute("DELETE FROM wikis WHERE id=?",(wiki["id"],)); con.commit(); con.close()
    for item in files:
        try: (UPLOADS/item["stored"]).unlink(missing_ok=True)
        except OSError: pass
    flash("Your wiki has been deleted.")
    return redirect(url_for("wiki_directory"))

@app.route("/register",methods=["GET","POST"])
def register():
    if current_user.is_authenticated: return redirect(url_for("home"))
    if request.method=="POST":
        username=request.form.get("username","").strip(); password=request.form.get("password","")
        if not re.fullmatch(r"[A-Za-z0-9_]{3,24}",username) or len(password)<10: flash("Username must be 3–24 letters/numbers/underscores; password needs 10+ characters.","error")
        else:
            con=db()
            owner_exists=con.execute("SELECT 1 FROM users WHERE is_owner=1 LIMIT 1").fetchone()
            # Reserve the owner identity for the requested username. Other first
            # registrations remain ordinary users until the owner account exists.
            is_owner=(username.casefold()=="test" and not owner_exists)
            role="bureaucrat" if is_owner else "user"
            try:
                con.execute("INSERT INTO users(username,password,role,is_owner,created) VALUES(?,?,?,?,?)",(username,generate_password_hash(password),role,1 if is_owner else 0,now())); con.commit()
                row=con.execute("SELECT * FROM users WHERE username=?",(username,)).fetchone(); con.close(); login_user(User(row)); flash("Welcome to CATDOG."); return redirect(url_for("home"))
            except sqlite3.IntegrityError: con.close(); flash("That username is already taken.","error")
    return render_template("auth.html",mode="Register")
@app.route("/login",methods=["GET","POST"])
def login_view():
    if request.method=="POST":
        con=db(); row=con.execute("SELECT * FROM users WHERE username=?",(request.form.get("username",""),)).fetchone(); con.close()
        if row and check_password_hash(row["password"],request.form.get("password","")): login_user(User(row)); return redirect(request.args.get("next") or url_for("home"))
        flash("Incorrect username or password.","error")
    return render_template("auth.html",mode="Login")
@app.route("/logout",methods=["POST"])
@login_required
def logout(): logout_user(); flash("You have logged out."); return redirect(url_for("home"))
@app.route("/user/<username>")
def profile(username):
    con=db(); u=con.execute("SELECT id,username,role,bio,created FROM users WHERE username=?",(username,)).fetchone()
    if not u: con.close(); abort(404)
    edits=con.execute("SELECT r.*,a.slug FROM revisions r JOIN articles a ON a.id=r.article_id WHERE editor_id=? ORDER BY r.id DESC LIMIT 20",(u["id"],)).fetchall(); con.close()
    return render_template("profile.html",u=u,edits=edits)
@app.route("/settings",methods=["GET","POST"])
@login_required
def settings():
    if request.method=="POST":
        bio=request.form.get("bio","")[:500]; theme=request.form.get("theme","light"); accent=request.form.get("accent","#2877b8")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}",accent): accent="#2877b8"
        con=db(); con.execute("UPDATE users SET bio=?,theme=?,accent=? WHERE id=?",(bio,theme if theme in ("light","dark") else "light",accent,current_user.id)); con.commit(); con.close(); flash("Preferences saved."); return redirect(url_for("settings"))
    return render_template("settings.html")
@app.route("/wiki/<slug>/talk",methods=["GET","POST"])
def talk(slug):
    a=get_article(slug)
    if not a: abort(404)
    if request.method=="POST":
        if not current_user.is_authenticated: abort(403)
        msg=request.form.get("message","").strip()
        if msg and len(msg)<=4000:
            con=db(); con.execute("INSERT INTO discussions(article_id,user_id,message,created) VALUES(?,?,?,?)",(a["id"],current_user.id,msg,now())); con.commit(); con.close(); flash("Discussion post added.")
        return redirect(url_for("talk",slug=slug))
    con=db(); rows=con.execute("SELECT d.*,u.username FROM discussions d LEFT JOIN users u ON u.id=d.user_id WHERE article_id=? ORDER BY d.id DESC",(a["id"],)).fetchall(); con.close()
    return render_template("talk.html",a=a,rows=rows)
@app.route("/watch/<slug>",methods=["POST"])
@login_required
def watch(slug):
    con=db(); a=con.execute("SELECT id FROM articles WHERE slug=?",(slug,)).fetchone()
    if not a: con.close(); abort(404)
    exists=con.execute("SELECT 1 FROM watchlists WHERE user_id=? AND article_id=?",(current_user.id,a["id"])).fetchone()
    if exists: con.execute("DELETE FROM watchlists WHERE user_id=? AND article_id=?",(current_user.id,a["id"])); flash("Removed from watchlist.")
    else: con.execute("INSERT INTO watchlists VALUES(?,?)",(current_user.id,a["id"])); flash("Added to watchlist.")
    con.commit(); con.close(); return redirect(url_for("article",slug=slug))
@app.route("/watchlist")
@login_required
def watchlist():
    con=db(); rows=con.execute("SELECT a.* FROM articles a JOIN watchlists w ON w.article_id=a.id WHERE w.user_id=? ORDER BY a.title",(current_user.id,)).fetchall(); con.close(); return render_template("listing.html",title="Your watchlist",rows=rows)
@app.route("/notifications")
@login_required
def notifications():
    con=db(); rows=con.execute("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 50",(current_user.id,)).fetchall(); con.execute("UPDATE notifications SET seen=1 WHERE user_id=?",(current_user.id,)); con.commit(); con.close(); return render_template("notifications.html",rows=rows)
@app.route("/wiki/<slug>/report",methods=["POST"])
@login_required
def report(slug):
    a=get_article(slug)
    if not a: abort(404)
    reason=request.form.get("reason","").strip()[:500]
    if reason:
        con=db(); con.execute("INSERT INTO reports(article_id,reporter_id,reason,created) VALUES(?,?,?,?)",(a["id"],current_user.id,reason,now())); con.commit(); con.close(); flash("Report sent to moderators.")
    return redirect(url_for("article",slug=slug))
@app.route("/upload",methods=["GET","POST"])
@login_required
def upload():
    if not can_edit(): abort(403)
    if request.method=="POST":
        f=request.files.get("file"); desc=request.form.get("description","")[:300]
        if not f or not f.filename or "." not in f.filename: flash("Choose a supported file.","error")
        else:
            ext=f.filename.rsplit(".",1)[1].lower()
            if ext not in ALLOWED: flash("Unsupported file type.","error")
            else:
                stored=secrets.token_hex(16)+"."+ext; path=UPLOADS/stored; f.save(path)
                if ext in {"png","jpg","jpeg","gif","webp"}:
                    try:
                        with Image.open(path) as im: im.verify()
                    except Exception: path.unlink(missing_ok=True); flash("The image file is invalid.","error"); return redirect(url_for("upload"))
                con=db(); con.execute("INSERT INTO uploads(filename,stored,description,uploader_id,created) VALUES(?,?,?,?,?)",(secure_filename(f.filename),stored,desc,current_user.id,now())); con.commit(); con.close(); flash("Upload complete.")
                return redirect(url_for("gallery"))
    return render_template("upload.html")
@app.route("/files/<stored>")
def files(stored):
    con=db()
    row=con.execute("SELECT filename FROM uploads WHERE stored=?",(stored,)).fetchone()
    if not row:
        row=con.execute("SELECT filename FROM wiki_images WHERE stored=?",(stored,)).fetchone()
    if not row:
        row=con.execute("SELECT title AS filename FROM wikis WHERE thumbnail=?",(stored,)).fetchone()
    con.close()
    if not row: abort(404)
    return send_from_directory(UPLOADS,stored,as_attachment=False,download_name=row["filename"] or stored)
@app.route("/gallery")
def gallery():
    con=db(); rows=con.execute("SELECT f.*,u.username FROM uploads f LEFT JOIN users u ON u.id=f.uploader_id ORDER BY f.id DESC").fetchall(); con.close(); return render_template("gallery.html",rows=rows)
@app.route("/contributions/<username>")
def contributions(username):
    con=db(); rows=con.execute("SELECT r.*,a.slug FROM revisions r JOIN articles a ON a.id=r.article_id JOIN users u ON u.id=r.editor_id WHERE u.username=? ORDER BY r.id DESC",(username,)).fetchall(); con.close(); return render_template("contributions.html",username=username,rows=rows)
@app.route("/admin",methods=["GET","POST"])
@role_required("administrator","bureaucrat","moderator")
def admin():
    con=db()
    if request.method=="POST":
        action=request.form.get("action")
        if action=="role" and current_user.is_owner:
            role=request.form.get("role"); uid=request.form.get("uid")
            target=con.execute("SELECT is_owner FROM users WHERE id=?",(uid,)).fetchone() if uid and uid.isdigit() else None
            if role in ROLES[1:] and target and not target["is_owner"] and int(uid)!=current_user.id:
                con.execute("UPDATE users SET role=? WHERE id=?",(role,uid)); con.commit(); flash("Role updated.")
            else: flash("The site owner cannot be modified.","error")
        elif action=="report":
            con.execute("UPDATE reports SET status='reviewed' WHERE id=?",(request.form.get("rid"),)); con.commit(); flash("Report marked reviewed.")
        elif action=="backup" and current_user.is_owner:
            target=BACKUPS/f"catdog-{datetime.now().strftime('%Y%m%d-%H%M%S')}.sqlite3"
            dest=sqlite3.connect(target); con.backup(dest); dest.close(); flash(f"Backup created: {target.name}")
        elif action=="maintenance" and current_user.is_owner:
            value=request.form.get("value","off"); con.execute("INSERT OR REPLACE INTO settings VALUES('maintenance',?)",(value,)); con.commit(); flash("Maintenance setting updated.")
    stats={k:con.execute(f"SELECT COUNT(*) n FROM {t}").fetchone()["n"] for k,t in {"articles":"articles","users":"users","revisions":"revisions","uploads":"uploads","reports":"reports"}.items()}
    users=con.execute("SELECT id,username,role,is_owner,created FROM users ORDER BY id").fetchall()
    reports=con.execute("SELECT r.*,a.title,u.username FROM reports r LEFT JOIN articles a ON a.id=r.article_id LEFT JOIN users u ON u.id=r.reporter_id ORDER BY r.id DESC").fetchall()
    edits=con.execute("SELECT r.*,a.title,u.username FROM revisions r JOIN articles a ON a.id=r.article_id LEFT JOIN users u ON u.id=r.editor_id ORDER BY r.id DESC LIMIT 10").fetchall()
    maintenance=con.execute("SELECT value FROM settings WHERE key='maintenance'").fetchone()
    con.close(); return render_template("admin.html",stats=stats,users=users,reports=reports,edits=edits,maintenance=maintenance["value"] if maintenance else "off")
@app.route("/print/<slug>")
def print_article(slug):
    a=get_article(slug)
    if not a: abort(404)
    return render_template("print.html",a=a)
@app.errorhandler(403)
def forbidden(e): return render_template("error.html",code=403,message="You do not have permission to access this page."),403
@app.errorhandler(404)
def missing(e): return render_template("error.html",code=404,message="The page you requested could not be found."),404
@app.errorhandler(413)
def too_large(e): return render_template("error.html",code=413,message="Upload exceeds the 8 MB limit."),413
if __name__=="__main__":
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT",5000)),debug=False)
