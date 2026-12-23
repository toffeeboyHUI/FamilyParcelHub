package com.familyparcel.app;

import org.json.JSONArray;
import org.json.JSONObject;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

final class FeedData {
    static final class Refresh {
        final String id,state,started,updated,completedAt,message;
        final int total,completed,succeeded,failed,skipped;
        Refresh(JSONObject data)throws Exception{
            id=text(data,"id");state=text(data,"state");started=text(data,"started_at");updated=text(data,"updated_at");completedAt=text(data,"completed_at");message=text(data,"message");
            total=count(data,"total");completed=count(data,"completed");succeeded=count(data,"succeeded");failed=count(data,"failed");skipped=count(data,"skipped");
            if(!state.matches("idle|queued|running|completed|failed")||(!id.isEmpty()&&!id.matches("[A-Za-z0-9_-]{1,100}"))||message.length()>4000)throw new Exception("invalid");
        }
        static int count(JSONObject data,String key)throws Exception{int value=data.optInt(key,0);if(value<0||value>10000)throw new Exception("invalid");return value;}
        boolean terminal(){return state.equals("completed")||state.equals("failed");}
        boolean active(){return state.equals("queued")||state.equals("running");}
    }
    static final class AttentionItem {
        final String accountId,kind,tone,title,reason,impact,action,lastAttempt,lastSuccess;final int pending,inTransit,covered;
        AttentionItem(JSONObject value)throws Exception{
            accountId=text(value,"account_id");kind=text(value,"kind");tone=text(value,"tone");title=text(value,"title");reason=text(value,"reason");impact=text(value,"impact");action=text(value,"action");lastAttempt=text(value,"last_attempt");lastSuccess=text(value,"last_success");
            if(!accountId.matches("[A-Za-z0-9_-]{1,100}")||!kind.matches("login|verification|query|partial|paused")||!tone.matches("danger|warning|info")||!impact.matches("pickup|coverage|none")||!action.matches("login|verify|retry|inspect")||title.isEmpty()||title.length()>200||reason.length()>4000||lastAttempt.length()>100||lastSuccess.length()>100)throw new Exception("invalid");
            if(kind.equals("login")&&!action.equals("login")||kind.equals("verification")&&!action.equals("verify")||kind.equals("paused")&&!action.equals("inspect")||!kind.matches("login|verification")&&action.matches("login|verify"))throw new Exception("invalid");
            pending=attentionCount(value,"pending_count");inTransit=attentionCount(value,"in_transit_count");covered=attentionCount(value,"covered_count");if(covered>pending)throw new Exception("invalid");
        }
    }
    static int attentionCount(JSONObject data,String key)throws Exception{Object value=data.opt(key);if(!(value instanceof Integer||value instanceof Long))throw new Exception("invalid");long count=((Number)value).longValue();if(count<0||count>10000)throw new Exception("invalid");return (int)count;}
    static final class Attention {
        final int actionCount,pickupCount,coverageCount;final List<AttentionItem> items=new ArrayList<>();
        Attention(JSONObject value)throws Exception{
            if(!(value.opt("schema_version") instanceof Integer)||value.optInt("schema_version")!=1)throw new Exception("invalid");actionCount=attentionCount(value,"action_count");pickupCount=attentionCount(value,"pickup_count");coverageCount=attentionCount(value,"coverage_count");JSONArray array=value.optJSONArray("items");if(array==null||array.length()>1000)throw new Exception("invalid");for(int i=0;i<array.length();i++){JSONObject item=array.optJSONObject(i);if(item==null)throw new Exception("invalid");AttentionItem record=new AttentionItem(item);items.add(record);}if(pickupCount>items.size()||coverageCount>items.size()||actionCount>items.size())throw new Exception("invalid");
        }
    }
    static final class Phone {
        final String id, owner, number, note;
        Phone(JSONObject data) {
            id = text(data, "id");
            owner = text(data, "owner");
            number = text(data, "phone");
            note = text(data, "note");
        }
    }
    static final class PhoneSorting {
        final String mode;final long revision;final List<String> manualIds=new ArrayList<>();
        PhoneSorting(JSONObject data)throws Exception{
            mode=text(data,"mode");Object version=data.opt("revision");
            if(!PhoneOrderLogic.mode(mode)||!(version instanceof Integer||version instanceof Long))throw new Exception("invalid");revision=((Number)version).longValue();
            if(revision<0||revision>9007199254740991L)throw new Exception("invalid");JSONArray ids=data.optJSONArray("manual_ids");if(ids==null||ids.length()>200)throw new Exception("invalid");
            for(int i=0;i<ids.length();i++){if(!(ids.opt(i) instanceof String))throw new Exception("invalid");manualIds.add(ids.getString(i));}if(!PhoneOrderLogic.validIds(manualIds))throw new Exception("invalid");
        }
    }
    static final class PhoneOrder {
        final PhoneSorting sorting;final List<Phone> phones=new ArrayList<>();
        PhoneOrder(JSONObject data)throws Exception{
            JSONObject order=data.optJSONObject("phone_sorting");JSONArray family=data.optJSONArray("phones");if(order==null||family==null||family.length()>200)throw new Exception("invalid");sorting=new PhoneSorting(order);List<String> ids=new ArrayList<>();
            for(int i=0;i<family.length();i++){JSONObject phone=family.optJSONObject(i);if(phone==null)throw new Exception("invalid");Phone value=new Phone(phone);phones.add(value);ids.add(value.id);}
            if(!PhoneOrderLogic.sameMembers(ids,sorting.manualIds))throw new Exception("invalid");
        }
    }
    static final class Event {
        String time, text, stage, stageOrigin, stateScope;
        List<String> sources = new ArrayList<>();
        Event(JSONObject data) {
            time = FeedData.text(data, "time"); text = FeedData.text(data, "text");
            stage = FeedData.text(data, "stage");
            String origin=FeedData.text(data,"stage_origin");stageOrigin=origin.equals("source")||origin.equals("derived")?origin:"";
            String scope=FeedData.text(data,"state_scope");stateScope=scope.equals("unmatched_lifecycle")?scope:"";
            JSONArray array = data.optJSONArray("sources");
            if (array != null) for (int i = 0; i < array.length(); i++) {
                JSONObject source = array.optJSONObject(i);
                if (source != null) addUnique(sources, FeedData.text(source, "label"));
            }
        }
    }
    static final class Parcel {
        final String detailRevision;
        String id, title, tracking, carrier, status, owner, phone, fullPhone, phoneKind, thumbnail;
        String code, location, locationGroup, updated, seen, statusText,collectedAt,completionBasis;
        String verificationLabel="",verificationMessage="",verificationTime="",statusConflictMessage="",querySuspendedMessage="";
        boolean pickupActionDeclared,pickupActionInvalid,orderRecord;String pickupActionKind="",pickupActionLabel="",pickupActionReason="";
        boolean logisticsDisplayDeclared;String logisticsDisplayKind="",logisticsDisplayLabel="",logisticsDisplayReason="";
        boolean review, codeReview, codeConflict,conflictsKnown,presenceKnown,trackingComplete,statusConflict,ownerConflict,carrierConflict,manualOverrideReview,retained,absent,manualCollected,querySuspended;
        final List<JSONObject> sources=new ArrayList<>();
        final List<JSONObject> codeSources=new ArrayList<>();
        final List<String> recipientIds = new ArrayList<>(), sourceLabels = new ArrayList<>(),sourceQueries=new ArrayList<>();
        final List<Event> events = new ArrayList<>();
        FeedLogic.LockerTiming lockerTiming;
        int sourceCount;
        Parcel(JSONObject data) {
            String revision;try{revision=java.util.Base64.getEncoder().encodeToString(java.security.MessageDigest.getInstance("SHA-256").digest(data.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8)));}catch(Exception unavailable){revision=data.toString();}detailRevision=revision;
            thumbnail = ProductImageUrl.safe(text(data,"thumbnail_url"));
            id = text(data, "id"); title = text(data, "title"); tracking = text(data, "tracking_number");
            carrier = text(data, "carrier"); status = text(data, "status"); owner = text(data, "owner");
            orderRecord="order".equals(text(data,"record_kind"));
            JSONObject logistics=data.optJSONObject("logistics_display");
            if(logistics!=null&&logistics.opt("kind") instanceof String&&logistics.opt("label") instanceof String&&logistics.opt("reason") instanceof String){
                String kind=text(logistics,"kind"),label=text(logistics,"label"),reason=text(logistics,"reason");
                if(kind.matches("current|history|order|none")&&(kind.equals("none")||!label.trim().isEmpty())&&label.length()<=80&&reason.length()<=240&&("in_transit".equals(status)?!kind.equals("none"):kind.equals("none"))){logisticsDisplayDeclared=true;logisticsDisplayKind=kind;logisticsDisplayLabel=label;logisticsDisplayReason=reason;}
            }
            phone = text(data, "phone"); fullPhone = text(data, "phone_full"); phoneKind = text(data, "phone_display_kind");
            location = text(data, "location_display"); if (location.isEmpty()) location = text(data, "location");
            locationGroup = text(data, "location_group_id");
            updated = text(data, "updated_at"); seen = text(data, "seen_at");
            collectedAt=text(data,"collected_at");
            completionBasis="native_pickup".equals(text(data,"completion_basis"))?"native_pickup":"";
            statusText = text(data, "status_raw");if(statusText.isEmpty())statusText=text(data,"status_text"); review = data.optBoolean("needs_review", false)||data.optBoolean("pickup_code_needs_review",false)||data.optBoolean("pickup_code_conflict",false);
            codeReview=data.optBoolean("pickup_code_needs_review",false);codeConflict=data.optBoolean("pickup_code_conflict",false);
            querySuspended=Boolean.TRUE.equals(data.opt("query_suspended"));if(querySuspended){String note=text(data,"query_suspended_message");querySuspendedMessage=!note.isEmpty()&&note.length()<=600?note:"来源已停用，显示上次物流；待启用账号核对。";}
            String conflictMessage=text(data,"status_conflict_message");if(conflictMessage.length()<=600)statusConflictMessage=conflictMessage;
            conflictsKnown=true;for(String key:new String[]{"pickup_code_needs_review","pickup_code_conflict","status_conflict","owner_conflict","carrier_conflict","manual_override_needs_review","tracking_number_complete"})if(!(data.opt(key) instanceof Boolean))conflictsKnown=false;trackingComplete=data.optBoolean("tracking_number_complete",false);statusConflict=data.optBoolean("status_conflict",false);ownerConflict=data.optBoolean("owner_conflict",false);carrierConflict=data.optBoolean("carrier_conflict",false);manualOverrideReview=data.optBoolean("manual_override_needs_review",false);
            absent=data.optBoolean("absent",false);manualCollected=data.optBoolean("manual_collected",false);presenceKnown=data.opt("absent") instanceof Boolean&&data.opt("manual_collected") instanceof Boolean;
            JSONArray codes=data.optJSONArray("pickup_code_sources");if(codes!=null)for(int i=0;i<codes.length();i++){JSONObject source=codes.optJSONObject(i);if(source!=null)codeSources.add(source);}
            JSONObject verification=data.optJSONObject("pickup_verification");
            if("pending".equals(status)&&!manualCollected&&verification!=null&&"receipt_uncertain".equals(text(verification,"kind"))){
                verificationLabel=text(verification,"label");if(verificationLabel.isEmpty())verificationLabel="取走待核实";
                verificationMessage=text(verification,"message");verificationTime=text(verification,"event_time");
            }
            JSONObject pickupAction=data.optJSONObject("pickup_action");
            pickupActionInvalid=data.has("pickup_action")&&!data.isNull("pickup_action");
            if(pickupAction!=null&&pickupAction.opt("kind") instanceof String&&pickupAction.opt("label") instanceof String&&pickupAction.opt("reason") instanceof String){
                String k=pickupAction.optString("kind"),l=pickupAction.optString("label"),r=pickupAction.optString("reason");
                if(k.matches("ready|code_missing|review|records_only|none")&&l.length()<=80&&r.length()<=600){pickupActionDeclared=true;pickupActionInvalid=false;pickupActionKind=k;pickupActionLabel=l;pickupActionReason=r;}
            }
            // A stale historical code must never become an actionable pickup code.
            code = "pending".equals(status)&&!absent&&!manualCollected&&data.opt("pickup_code") instanceof String&&FeedLogic.usablePickupCode(text(data,"pickup_code")) ? text(data, "pickup_code") : "";
            JSONObject timing=data.optJSONObject("locker_timing");
            if(timing!=null&&timing.opt("stale") instanceof Boolean&&timing.opt("reference_hours") instanceof Integer&&timing.optInt("reference_hours")==18){
                boolean fields=true;for(String key:new String[]{"kind","basis","stored_at","deadline_at","reset_observed_at","observed_at","label","message"})if(!(timing.opt(key) instanceof String))fields=false;
                if(fields&&text(timing,"label").length()<=80){FeedLogic.LockerTiming parsed=new FeedLogic.LockerTiming(text(timing,"kind"),text(timing,"basis"),text(timing,"stored_at"),text(timing,"deadline_at"),text(timing,"reset_observed_at"),text(timing,"observed_at"),timing.optBoolean("stale"),text(timing,"message"));if(parsed.valid())lockerTiming=parsed;}
            }
            JSONObject attention = data.optJSONObject("pickup_attention");
            retained = UiLogic.currentPickup(this) && attention != null && "retained".equals(text(attention, "kind"));
            JSONArray ids = data.optJSONArray("recipient_phone_ids");
            if (ids != null) for (int i = 0; i < ids.length(); i++) addUnique(recipientIds, ids.optString(i, ""));
            Set<String> accountIds = new HashSet<>();
            JSONArray sources = data.optJSONArray("sources");
            if (sources != null) for (int i = 0; i < sources.length(); i++) {
                JSONObject source = sources.optJSONObject(i);
                if (source == null) continue;
                this.sources.add(source);
                addUnique(sourceLabels, text(source, "label"));
                String queried=text(source,"seen_at");if(!queried.isEmpty())addUnique(sourceQueries,text(source,"label")+"  "+queried);
                String accountId = text(source, "account_id");
                if (!accountId.isEmpty()) accountIds.add(accountId);
            }
            sourceCount = accountIds.isEmpty() ? sourceLabels.size() : accountIds.size();
            JSONArray timeline = data.optJSONArray("events");
            if (timeline != null) for (int i = 0; i < Math.min(timeline.length(), 2000); i++) {
                JSONObject event = timeline.optJSONObject(i);
                if (event != null && (!text(event, "text").isEmpty() || !text(event, "stage").isEmpty())) events.add(new Event(event));
            }
        }
        String title() { return title.isEmpty() ? (carrier.isEmpty() ? "包裹" : carrier + "包裹") : title; }
        Event collectionSummary(){
            if(status.equals("collected")&&statusConflict&&!statusText.isEmpty()){
                java.time.Instant collected=FeedLogic.transportInstant(collectedAt);
                if(collected!=null)for(Event event:events)if(statusText.trim().equals(event.text.trim())&&collected.equals(FeedLogic.transportInstant(event.time)))return event;
            }
            return null;
        }
        Event currentEvent(){Event collected=collectionSummary();return collected!=null?collected:events.isEmpty()?null:events.get(0);}
        java.time.Instant completionInstant(){
            if(!status.equals("collected")&&!manualCollected)return null;
            // The ledger's collected_at is the confirmation time, not actual pickup.
            java.time.Instant explicit=manualCollected?null:FeedLogic.transportInstant(collectedAt);if(explicit!=null)return explicit;if(statusConflict)return null;
            java.time.Instant latest=null;boolean withdrawalOnly=completionBasis.equals("native_pickup");
            for(Event event:events)if(FeedLogic.completionNode(event.text,event.stage,event.stageOrigin,event.stateScope,withdrawalOnly)){
                java.time.Instant point=FeedLogic.transportInstant(event.time);if(point==null)return null;if(latest==null||point.isAfter(latest))latest=point;
            }return latest;
        }
        String location() { return location.isEmpty() ? "取件地点待补充" : location; }
        String group() { return FeedLogic.locationKey(locationGroup,location); }
        boolean historical(){if(UiLogic.currentPickup(this)||UiLogic.pickupAction(this).equals("records_only"))return false;List<String> dates=new ArrayList<>();for(Event event:events)if(!event.text.trim().isEmpty())dates.add(event.time);return FeedLogic.historicalEvents(status,dates,java.time.Instant.now());}
        String type() {
            String provider = sourceLabels.stream().anyMatch(s -> s.contains("丰巢")) ? "fengchao" : "";
            return FeedLogic.typeOfLocation(provider, location);
        }
        String ownerLine(boolean reveal) {
            String caption = owner.isEmpty() ? "收件号码" : owner;
            String number = FeedLogic.displayPhone(fullPhone, phone, reveal);
            if ("account".equals(phoneKind)) caption += "（查询账号）";
            if ("ambiguous".equals(phoneKind)) caption += "（待核对）";
            return caption + "  ·  " + number;
        }
    }

    final String generatedAt;
    final long interval;
    final Refresh refresh;
    final PhoneSorting phoneSorting;
    final Attention attention;
    final List<Parcel> parcels = new ArrayList<>();
    final List<Phone> phones = new ArrayList<>();
    final List<JSONObject> accounts = new ArrayList<>();
    final java.util.Map<String,Integer> queryIntervals=new java.util.LinkedHashMap<>();

    FeedData(String json) throws Exception {
        JSONObject root = new JSONObject(json);
        if (root.optInt("schema_version", 0) != 1 || root.optJSONArray("parcels") == null || text(root, "generated_at").isEmpty()) throw new Exception("invalid");
        Attention notices=null;try{JSONObject value=root.optJSONObject("attention");if(value!=null)notices=new Attention(value);}catch(Exception invalidAttention){}attention=notices;
        generatedAt = text(root, "generated_at");
        interval = Math.max(60, Math.min(3600, root.optLong("interval", 120)));
        JSONObject progress=root.optJSONObject("refresh");refresh=progress==null?null:new Refresh(progress);
        PhoneSorting sorting=null;try{JSONObject order=root.optJSONObject("phone_sorting");if(order!=null)sorting=new PhoneSorting(order);}catch(Exception invalidOrder){}phoneSorting=sorting;
        JSONObject intervals=root.optJSONObject("query_intervals");if(intervals!=null){java.util.Iterator<String> keys=intervals.keys();while(keys.hasNext()){String provider=keys.next();int seconds=intervals.optInt(provider,0);if(provider.matches("[a-z_]{1,40}")&&seconds>=60&&seconds<=86400)queryIntervals.put(provider,seconds);}}
        JSONArray items = root.getJSONArray("parcels");
        if (items.length() > 10000) throw new Exception("invalid");
        Set<String> seenIds = new HashSet<>();
        for (int i = 0; i < items.length(); i++) {
            JSONObject parcel = items.optJSONObject(i);
            if (parcel == null || text(parcel, "id").isEmpty()) throw new Exception("invalid");
            Parcel value = new Parcel(parcel);
            if (!seenIds.add(value.id)) throw new Exception("invalid");
            parcels.add(value);
        }
        JSONArray family = root.optJSONArray("phones");
        if (family != null) for (int i = 0; i < Math.min(family.length(), 200); i++) if (family.optJSONObject(i) != null) phones.add(new Phone(family.optJSONObject(i)));
        JSONArray platforms = root.optJSONArray("accounts");
        if (platforms != null) for (int i = 0; i < Math.min(platforms.length(), 1000); i++) if (platforms.optJSONObject(i) != null) accounts.add(platforms.optJSONObject(i));
    }
    static String text(JSONObject data, String key) {
        Object value = data.opt(key);
        return value instanceof String ? (String) value : "";
    }
    static void addUnique(List<String> values, String value) { if (value != null && !value.isEmpty() && !values.contains(value)) values.add(value); }
}
