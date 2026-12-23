"""Synthetic product artwork never changes physical parcel classification."""
import pytest
from app.product_media import product_thumbnail
from app.providers.pdd_assistant import _parcel, PICKUP

GOOD = "https://img.pddpic.com/synthetic-thumb.jpg"
@pytest.mark.parametrize("url", ["http://img.pddpic.com/a.jpg", "https://img.pddpic.com.evil.example/a.jpg", "https://u@img.pddpic.com/a.jpg", "https://127.0.0.1/a", "https://img.pddpic.com:443/a", "data:image/png;base64,a", "https://img.pddpic.com/a?token=secret", "https://img.pddpic.com/a#part", "https://img.pddpic.com/a\n", None])
def test_invalid_artwork_is_ignored_without_failing_pickup(url):
    assert product_thumbnail(url) == ""
    p = _parcel({"tracking_number":"SYNTHETIC_IMAGE_TRACK", "pick_code":"1-2-30", "thumbnail_url":url}, PICKUP)
    assert p.status == "pending" and p.pickup_code == "1-2-30" and p.thumbnail_url == ""

def test_image_is_an_optional_decoration_of_the_same_waybill():
    row={"tracking_number":"SYNTHETIC_IMAGE_TRACK", "pick_code":"1-2-30", "thumbnail_url":GOOD}
    one=_parcel(row, PICKUP);row.pop("thumbnail_url");two=_parcel(row,PICKUP)
    assert one.thumbnail_url == GOOD and not one.title
    assert (one.source_id,one.status,one.pickup_code)==(two.source_id,two.status,two.pickup_code)


def test_exact_waybill_merge_keeps_artwork_and_conflicting_images_do_not_misidentify(tmp_path):
    from app.storage import Store
    from app.providers.base import Parcel, SyncResult
    from app.mobile_feed import build_mobile_feed
    store=Store(tmp_path / "db")
    a=store.add_account("pdd","合成来源甲")["id"];b=store.add_account("cainiao","合成来源乙")["id"]
    for key in (a,b):store.save_credentials(key,{"synthetic":True})
    shared=dict(tracking_number="SYNTHETIC_IMAGE_TRACK",carrier="中通",status="pending",pickup_code="1-2-30")
    store.success(a,SyncResult([Parcel(source_id="SYNTH_IMAGE_A",thumbnail_url=GOOD,**shared)]))
    store.success(b,SyncResult([Parcel(source_id="SYNTH_IMAGE_B",title="合成名称",**shared)]))
    rows=store.parcels();assert len(rows)==1 and rows[0]["thumbnail_url"]==GOOD and rows[0]["title"]=="合成名称"
    mobile=build_mobile_feed({"parcels":rows,"accounts":store.accounts(),"phones":[]})
    assert mobile["parcels"][0]["thumbnail_url"]==GOOD
    store.success(b,SyncResult([Parcel(source_id="SYNTH_IMAGE_B",thumbnail_url="https://img.pddpic.com/synthetic-other.jpg",**shared)]))
    assert len(store.parcels())==1 and store.parcels()[0]["thumbnail_url"]==""
    assert store.parcels()[0]["pickup_code"]=="1-2-30" and store.parcels()[0]["status"]=="pending"
    store.db.close()


def test_browser_policy_permits_only_the_specific_public_product_image_hosts(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    app=create_app(tmp_path, scheduler=False)
    with TestClient(app) as client:
        response=client.get("/api/health")
        policy=response.headers["Content-Security-Policy"]
        directives=dict(part.strip().split(" ",1) for part in policy.split(";") if part.strip())
        assert directives["img-src"].split()==["'self'","data:","blob:","https://img.pddpic.com","https://commimg.pddpic.com","https://funimg.pddpic.com","https://images.pinduoduo.com"]
        assert directives["script-src"]=="'self'" and directives["connect-src"]=="'self'"
