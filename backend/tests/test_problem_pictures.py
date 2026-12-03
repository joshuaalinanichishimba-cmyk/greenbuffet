"""Pictures on a problem report, against the isolated test server.

    python -m pytest tests/test_problem_pictures.py

Only the person who reported a problem adds pictures to it, only they and IT
see them, only real images are kept (re-drawn, so hidden data in the file is
dropped), and a report takes at most three.
"""
import io

from PIL import Image

from test_money_flows import api, cashier, make_user, owner  # noqa: F401


def png(colour=(200, 40, 40), size=(64, 48), exif=False) -> bytes:
    out = io.BytesIO()
    img = Image.new("RGB", size, colour)
    if exif:
        data = Image.Exif()
        data[0x010F] = "Secret camera maker"
        img.save(out, "JPEG", exif=data)
    else:
        img.save(out, "PNG")
    return out.getvalue()


def report(token):
    r = api("POST", "/tickets", token, json={"description": "The printer prints blank paper", "module": "printer",
                                              "priority": "normal"})
    assert r.status_code == 201, r.text
    return r.json()


def send(token, ticket_id, content, name="shot.png", kind="image/png"):
    return api("POST", f"/tickets/{ticket_id}/screenshots", token, files={"file": (name, content, kind)})


def test_the_reporter_adds_pictures_and_only_they_and_it_see_them(owner, cashier):  # noqa: F811
    t = report(cashier["token"])
    r = send(cashier["token"], t["id"], png())
    assert r.status_code == 201, r.text
    shot = r.json()["screenshots"][0]
    mine = api("GET", f"/tickets/{t['id']}/screenshots/{shot}", cashier["token"])
    assert mine.status_code == 200 and mine.headers["content-type"] == "image/jpeg"
    other = make_user(owner, "cashier")
    assert api("GET", f"/tickets/{t['id']}/screenshots/{shot}", other["token"]).status_code == 404
    assert send(other["token"], t["id"], png()).status_code == 404
    it = make_user(owner, "it")
    assert api("GET", f"/tickets/{t['id']}/screenshots/{shot}", it["token"]).status_code == 200
    assert shot in [x for x in api("GET", f"/it/tickets/{t['id']}", it["token"]).json()["screenshots"]]
    # IT can see it but does not add to someone else's report.
    assert send(it["token"], t["id"], png()).status_code == 403


def test_only_real_pictures_are_kept_and_hidden_data_is_dropped(cashier):  # noqa: F811
    t = report(cashier["token"])
    fake = send(cashier["token"], t["id"], b"<script>alert(1)</script>", name="x.png")
    assert fake.status_code == 422
    assert send(cashier["token"], t["id"], b"", name="empty.png").status_code == 422
    r = send(cashier["token"], t["id"], png(exif=True), name="photo.jpg", kind="image/jpeg")
    assert r.status_code == 201
    stored = api("GET", f"/tickets/{t['id']}/screenshots/{r.json()['screenshots'][0]}", cashier["token"]).content
    assert b"Secret camera maker" not in stored
    assert not Image.open(io.BytesIO(stored)).getexif()


def test_at_most_three_pictures(cashier):  # noqa: F811
    t = report(cashier["token"])
    for colour in ((1, 2, 3), (4, 5, 6), (7, 8, 9)):
        assert send(cashier["token"], t["id"], png(colour)).status_code == 201
    assert send(cashier["token"], t["id"], png()).status_code == 409
    mine = [x for x in api("GET", "/tickets/mine", cashier["token"]).json() if x["id"] == t["id"]][0]
    assert len(mine["screenshots"]) == 3


def test_each_picture_keeps_its_own_file(cashier):  # noqa: F811
    # Before 1.35.0 the file was named before the record had an id, so every
    # picture went to ticket/None.jpg and the newest replaced all the others.
    first, second = report(cashier["token"]), report(cashier["token"])
    a = send(cashier["token"], first["id"], png(colour=(250, 0, 0))).json()["screenshots"][0]
    b = send(cashier["token"], second["id"], png(colour=(0, 0, 250))).json()["screenshots"][0]
    assert a != b
    red = Image.open(io.BytesIO(api("GET", f"/tickets/{first['id']}/screenshots/{a}", cashier["token"]).content))
    blue = Image.open(io.BytesIO(api("GET", f"/tickets/{second['id']}/screenshots/{b}", cashier["token"]).content))
    assert red.getpixel((5, 5))[0] > 200 and red.getpixel((5, 5))[2] < 60
    assert blue.getpixel((5, 5))[2] > 200 and blue.getpixel((5, 5))[0] < 60


def test_uploaded_documents_keep_their_own_files(owner):  # noqa: F811
    # The same fault hit every upload: menu photos, receipts, the logo.
    ids = []
    for colour in ((250, 0, 0), (0, 250, 0)):
        r = api("POST", "/settings/files", owner, files={"file": ("p.png", png(colour=colour), "image/png")},
                data={"kind": "photo", "attached_to": "other"})
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    got = [Image.open(io.BytesIO(api("GET", f"/settings/files/{i}", owner).content)).convert("RGB").getpixel((5, 5))
           for i in ids]
    assert got[0][0] > 200 and got[1][1] > 200
    records = api("GET", "/settings/files", owner).json()
    paths = {d["id"]: d.get("path", "") for d in records if d["id"] in ids}
    assert all("None" not in p for p in paths.values())
