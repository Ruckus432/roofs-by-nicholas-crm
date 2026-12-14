from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from .. import db
from ..models import Customer
from . import admin_required, form_str

bp = Blueprint("customers", __name__, url_prefix="/customers")

FIELDS = ["first_name", "last_name", "business_name", "email", "phone", "alt_phone",
          "street", "city", "state", "zip", "source", "notes"]


def _fill(c):
    for f in FIELDS:
        setattr(c, f, form_str(f))
    if c.email:
        c.email = c.email.lower()


def _valid(c):
    if not (c.first_name or c.last_name or c.business_name):
        return "Enter a name or a business name."
    return None


@bp.route("/")
@login_required
def index():
    q = (request.args.get("q") or "").strip()
    query = Customer.query
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Customer.first_name.ilike(like), Customer.last_name.ilike(like),
                                 Customer.business_name.ilike(like), Customer.phone.ilike(like),
                                 Customer.email.ilike(like), Customer.street.ilike(like)))
    customers = query.order_by(Customer.last_name, Customer.first_name, Customer.business_name).all()
    return render_template("customers/index.html", customers=customers, q=q)


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    c = Customer(state="TX")
    error = None
    if request.method == "POST":
        _fill(c)
        error = _valid(c)
        if not error:
            db.session.add(c)
            db.session.commit()
            flash("Customer added.", "ok")
            if request.form.get("then") == "job":
                return redirect(url_for("jobs.new", customer_id=c.id))
            return redirect(url_for("customers.show", cid=c.id))
    return render_template("customers/form.html", c=c, error=error)


@bp.route("/<int:cid>")
@login_required
def show(cid):
    c = db.session.get(Customer, cid) or abort(404)
    return render_template("customers/show.html", c=c)


@bp.route("/<int:cid>/edit", methods=["GET", "POST"])
@login_required
def edit(cid):
    c = db.session.get(Customer, cid) or abort(404)
    error = None
    if request.method == "POST":
        _fill(c)
        error = _valid(c)
        if not error:
            db.session.commit()
            flash("Saved.", "ok")
            return redirect(url_for("customers.show", cid=c.id))
    return render_template("customers/form.html", c=c, error=error)


@bp.route("/<int:cid>/delete", methods=["POST"])
@login_required
@admin_required
def delete(cid):
    c = db.session.get(Customer, cid) or abort(404)
    if c.jobs:
        flash("This customer has jobs. Delete the jobs first.", "error")
        return redirect(url_for("customers.show", cid=c.id))
    db.session.delete(c)
    db.session.commit()
    flash("Customer deleted.", "ok")
    return redirect(url_for("customers.index"))
