package com.familyparcel.app;

import java.util.List;
import java.util.ArrayList;

import org.json.JSONObject;
import java.util.Locale;

/** Presentation rules only. No network calls or account inference. */
final class UiLogic {
    /** Available activity content bounds, not a physical-device model or screen size. */
    static final class LayoutPolicy {
        final int width,height,controlHeight,pickupColumns,familyColumns,dialogWidth,dialogHeight;
        final float fontScale;
        final boolean shortWindow,shortTitle,stackFamilyIdentity;
        LayoutPolicy(int width,int height,float font,int preferredColumns){
            this.width=Math.max(200,width);this.height=Math.max(180,height);
            fontScale=Float.isFinite(font)&&font>0?font:1f;
            controlHeight=Math.max(44,(int)Math.ceil(22*fontScale+18));
            int lane=(this.width-40)/2;
            pickupColumns=preferredColumns==2&&lane>=Math.ceil(150*Math.max(1,fontScale))?2:1;
            familyColumns=(this.width-63)/2>=Math.ceil(124*fontScale+16)?2:1;
            shortWindow=this.height<480;
            shortTitle=shortWindow||this.width<Math.ceil(225+100*fontScale);
            stackFamilyIdentity=this.width<Math.ceil(315*fontScale);
            dialogWidth=Math.min(680,this.width-20);
            dialogHeight=Math.max(160,Math.min(940,this.height-16));
        }
    }
    static final String MISSING_PRODUCT="商品信息待补充";
    static JSONObject sourceAccount(JSONObject source,java.util.List<JSONObject> accounts){for(JSONObject a:accounts)if(!source.optString("account_id","").isEmpty()&&source.optString("account_id").equals(a.optString("id","")))return a;return null;}
    private static boolean trueFlag(Object value){return Boolean.TRUE.equals(value)||value instanceof Number&&((Number)value).doubleValue()==1d;}
    private static boolean configuredScopes(JSONObject account){Object revision=account.opt("source_scope_revision");return revision instanceof Number&&Double.isFinite(((Number)revision).doubleValue())&&((Number)revision).doubleValue()>0&&((Number)revision).doubleValue()<=9007199254740991d&&((Number)revision).doubleValue()==Math.rint(((Number)revision).doubleValue());}
    private static boolean strictFlag(Object value){return value instanceof Boolean||value instanceof Number&&(((Number)value).doubleValue()==0d||((Number)value).doubleValue()==1d);}
    private static boolean scopeMetadata(JSONObject source,JSONObject account){if(source==null||account==null||!configuredScopes(account)||!"pdd".equals(FeedData.text(source,"provider"))||!"pdd".equals(FeedData.text(account,"provider")))return false;Object scope=source.opt("source_scope");return scope instanceof String&&(((String)scope).isEmpty()||((String)scope).matches("assistant_receive|assistant_pickup"))&&strictFlag(source.opt("source_scope_enabled"))&&source.opt("source_scope_status") instanceof String;}
    static boolean scopedSourcePaused(JSONObject source,JSONObject account){
        if(!scopeMetadata(source,account)||!queryAccountEnabled(account)||!loginState(account).kind.equals("authenticated")||!FeedData.text(account,"status").matches("ready|success|partial|incomplete|pagination")||!health(account).kind.matches("ready|partial")||trueFlag(source.opt("source_scope_enabled"))||!FeedData.text(source,"source_scope_status").equals("paused"))return false;
        org.json.JSONArray scopes=account.optJSONArray("source_scopes");JSONObject current=null;int count=0;if(scopes!=null)for(int i=0;i<scopes.length();i++){JSONObject row=scopes.optJSONObject(i);if(row!=null&&FeedData.text(source,"source_scope").equals(FeedData.text(row,"source_scope"))){current=row;count++;}}
        return count==1&&strictFlag(current.opt("enabled"))&&!trueFlag(current.opt("enabled"));
    }
    static boolean retiredSourcePaused(JSONObject source,JSONObject account){if(source==null||account==null)return false;Object value=account.opt("enabled");boolean stopped=Boolean.FALSE.equals(value)||value instanceof Number&&((Number)value).doubleValue()==0d;String provider=FeedData.text(source,"provider");return stopped&&Boolean.TRUE.equals(source.opt("query_suspended"))&&FeedData.text(source,"health").equals("paused")&&provider.matches("cainiao|fengchao|jd|pdd")&&provider.equals(FeedData.text(account,"provider"));}
    static boolean scopedPickupSourceReady(JSONObject source,JSONObject account){
        if(source==null||account==null||!configuredScopes(account))return false;
        String success=FeedData.text(source,"last_success");org.json.JSONArray scopes=account.optJSONArray("source_scopes");JSONObject current=null;int count=0;
        if(scopes!=null)for(int i=0;i<scopes.length();i++){JSONObject row=scopes.optJSONObject(i);if(row!=null&&"assistant_pickup".equals(FeedData.text(row,"source_scope"))){current=row;count++;}}
        boolean match=count==1&&trueFlag(current.opt("enabled"))&&"ready".equals(FeedData.text(current,"status"))&&success.equals(FeedData.text(current,"last_success"))&&success.equals(FeedData.text(current,"last_attempt"));
        return FeedLogic.assistantPickupSourceReady(FeedData.text(account,"provider"),queryAccountEnabled(account),loginState(account).kind,FeedData.text(account,"status"),health(account).kind,FeedData.text(source,"provider"),FeedData.text(source,"source_scope"),trueFlag(source.opt("source_scope_enabled")),Boolean.FALSE.equals(source.opt("absent")),FeedData.text(source,"source_scope_status"),success,match);
    }
    static Health sourceHealth(JSONObject source,JSONObject account){
        Health parent=health(account);
        if(retiredSourcePaused(source,account))return new Health("paused","来源已停用","muted","此账号来源已停用，保留上次记录供核对。","原始来源和历史仍可查看。");
        if(scopeMetadata(source,account)){
            String login=loginState(account).kind;if(login.equals("expired"))return fallback("auth","");if(login.equals("verification"))return fallback("verification","");
            JSONObject raw=new JSONObject();try{raw.put("status",account.opt("status")).put("enabled",account.opt("enabled")).put("has_credentials",account.opt("has_credentials"));}catch(Exception ignored){}Health actual=health(raw);
            if(actual.kind.matches("auth|verification|rate_limit|network|upstream|invalid_response"))return actual;
            if(!parent.kind.matches("ready|partial"))return parent;
        }
        if(scopedSourcePaused(source,account))return new Health("paused","范围已停用","muted","此查询范围已停用，保留上次记录供核对。","原始来源和历史仍可查看。");
        return scopedPickupSourceReady(source,account)?new Health("ready","取件查询正常","success","当前待取范围查询成功；收件范围独立更新。","无需重新登录。"):parent;
    }
    static String queryCoverageText(List<JSONObject> accounts){
        boolean assistant=false;String coverage="partial";
        for(JSONObject account:accounts){if(!queryAccountEnabled(account)||!"pdd".equals(FeedData.text(account,"provider"))||!configuredScopes(account))continue;boolean receive=false,pickup=false;org.json.JSONArray scopes=account.optJSONArray("source_scopes");if(scopes!=null)for(int i=0;i<scopes.length();i++){JSONObject row=scopes.optJSONObject(i);if(row==null||!trueFlag(row.opt("enabled")))continue;receive|="assistant_receive".equals(FeedData.text(row,"source_scope"));pickup|="assistant_pickup".equals(FeedData.text(row,"source_scope"));}if(receive&&pickup){assistant=true;String hint=receiveCoverage(account);if(hint.equals("paged")||hint.equals("first")&&!coverage.equals("paged"))coverage=hint;}}
        return FeedLogic.queryCoverageText(assistant,coverage);
    }
    static String receiveCoverage(JSONObject account){if(!queryAccountEnabled(account)||!loginState(account).kind.equals("authenticated")||!health(account).kind.matches("ready|partial"))return "partial";org.json.JSONArray scopes=account.optJSONArray("source_scopes");int count=0;String kind="partial";if(scopes!=null)for(int i=0;i<scopes.length();i++){JSONObject row=scopes.optJSONObject(i);if(row!=null&&trueFlag(row.opt("enabled"))&&FeedData.text(row,"source_scope").equals("assistant_receive")){count++;kind=FeedLogic.currentReceiveCoverage(true,FeedData.text(row,"status"),FeedData.text(row,"last_attempt"),FeedData.text(row,"last_success"),FeedData.text(row,"message"));}}return count==1?kind:"partial";}
    static String receiveCoverageLabel(JSONObject account){String kind=receiveCoverage(account);return kind.equals("paged")?"收件分页观察，非全量":kind.equals("first")?"收件清单仅首屏":"收件范围未查全";}
    static boolean trustedPickupWithPartial(FeedData.Parcel p,java.util.List<JSONObject> accounts){
        if(p.querySuspended)return false;
        if(!currentPickup(p)||!p.presenceKnown||!p.conflictsKnown||!p.trackingComplete||p.code.isEmpty()||p.codeReview||p.codeConflict||p.statusConflict||p.ownerConflict||p.carrierConflict||p.manualOverrideReview||!p.verificationLabel.isEmpty())return false;
        boolean partial=false,paused=false;
        for(JSONObject source:p.sources){JSONObject a=sourceAccount(source,accounts);if(scopedSourcePaused(source,a)||retiredSourcePaused(source,a)){paused=true;continue;}if(!Boolean.FALSE.equals(source.opt("absent"))||a==null)return false;String kind=sourceHealth(source,a).kind;if(!kind.equals("ready")&&!kind.equals("partial"))return false;partial|=kind.equals("partial");}
        for(JSONObject s:p.codeSources){JSONObject a=sourceAccount(s,accounts);if(a==null||!queryAccountEnabled(a)||!Boolean.TRUE.equals(a.opt("has_credentials"))||!loginState(a).kind.equals("authenticated")||!FeedLogic.pickupCodeSourceMatches(s.optString("status"),Boolean.FALSE.equals(s.opt("absent")),Boolean.TRUE.equals(s.opt("eligible")),p.code,s.optString("pickup_code")))continue;
            if(s.optString("provider").equals("fengchao")&&s.optString("health").equals("ready")&&health(a).kind.equals("ready")&&(partial||paused))return true;
            if(s.optString("provider").equals("pdd")&&scopedPickupSourceReady(s,a)&&!FeedData.text(s,"source_id").isEmpty())for(JSONObject part:p.sources)if(FeedData.text(part,"account_id").equals(FeedData.text(s,"account_id"))&&FeedData.text(part,"source_id").equals(FeedData.text(s,"source_id"))&&scopedPickupSourceReady(part,a))return true;
        }
        return false;
    }
    static String verifiedPickupScopeSummary(FeedData.Parcel p,List<JSONObject> accounts){boolean receive=false,other=false,first=false,paged=false,unknown=false;for(JSONObject source:p.sources)if(sourceHealth(source,sourceAccount(source,accounts)).kind.equals("partial")){if(FeedData.text(source,"source_scope").equals("assistant_receive")&&trueFlag(source.opt("source_scope_enabled"))&&FeedData.text(source,"source_scope_status").equals("partial")){receive=true;String hint=receiveCoverage(sourceAccount(source,accounts));first|=hint.equals("first");paged|=hint.equals("paged");unknown|=hint.equals("partial");}else other=true;}String coverage=!unknown&&paged&&!first?"paged":!unknown&&first&&!paged?"first":"partial";return FeedLogic.verifiedPickupScopeSummary(receive,other,coverage);}

    static String productTitle(FeedData.Parcel p){
        String title=p.title==null?"":p.title.trim();
        if(title.isEmpty())return MISSING_PRODUCT;
        String compact=title.replaceAll("\\s+","");
        for(String placeholder:new String[]{"包裹","快递","待核对包裹","平台包裹","平台订单信息","商品信息","商品信息待补充"})if(compact.equals(placeholder))return MISSING_PRODUCT;
        for(String platform:new String[]{"菜鸟","菜鸟裹裹","丰巢","京东","拼多多","淘宝","天猫"})for(String suffix:new String[]{"","订单","包裹","快递"})if(compact.equals(platform+suffix))return MISSING_PRODUCT;
        String carrier=p.carrier==null?"":p.carrier.replaceAll("\\s+","");
        String bare=carrier.replaceAll("(快递|速递|物流)$","");
        String candidate=compact.replaceAll("(快递|速递|物流)$","");
        if(compact.equals(p.tracking)||compact.equals(carrier)||compact.equals(carrier+"快递")||(!bare.isEmpty()&&(candidate.equals(bare)||compact.equals(bare+"包裹")||compact.equals(carrier+"包裹"))))return MISSING_PRODUCT;
        return title;
    }
    static String pickupAction(FeedData.Parcel p){if(p.orderRecord)return "none";boolean paused=p.querySuspended&&!(p.pickupActionDeclared&&p.pickupActionKind.equals("records_only"));return FeedLogic.pickupAction(p.status,p.absent,p.manualCollected,p.code,p.statusConflict||p.codeConflict||p.ownerConflict||p.carrierConflict||p.manualOverrideReview||paused||p.pickupActionInvalid,p.pickupActionDeclared,p.pickupActionKind,!p.verificationLabel.isEmpty());}
    static String pickupActionLabel(FeedData.Parcel p){String k=pickupAction(p);if(k.equals("records_only"))return "历史收件记录";if(p.pickupActionDeclared&&k.equals(p.pickupActionKind)&&!p.pickupActionLabel.isEmpty())return p.pickupActionLabel;return k.equals("records_only")?"收件记录":k.equals("review")?"状态待核对":k.equals("code_missing")?"待取 · 暂无取件码":k.equals("ready")?"等待取件":FeedLogic.statusLabel(p.status,p.manualCollected);}
    static String pickupActionReason(FeedData.Parcel p){String k=pickupAction(p);if(k.equals("records_only"))return "暂无当前待取证据。"+(p.pickupActionDeclared?p.pickupActionReason:"");if(p.pickupActionDeclared&&k.equals(p.pickupActionKind))return p.pickupActionReason;return k.equals("records_only")?"上次记录只包含代收或投递信息，未确认当前待取。":k.equals("review")?"已保留上次记录，请联网更新后核对当前状态。":"";}
    static boolean currentPickup(FeedData.Parcel p) {return pickupAction(p).matches("ready|code_missing");}
    static boolean uncertainPickup(FeedData.Parcel p) {return "records_only".equals(pickupAction(p));}
    static boolean pickupRecord(FeedData.Parcel p){String kind=pickupAction(p);return "pending".equals(p.status)&&!p.manualCollected&&(kind.equals("records_only")||p.absent&&!kind.equals("review"));}
    static final class PickupPlace {
        final String id,name;int count;
        PickupPlace(String id,String name){this.id=id;this.name=name;}
    }
    static java.util.List<PickupPlace> pickupPlaces(java.util.List<FeedData.Parcel> parcels,String phoneId){
        java.util.Map<String,PickupPlace> groups=new java.util.LinkedHashMap<>();
        for(FeedData.Parcel p:parcels)if(currentPickup(p)&&(phoneId==null||phoneId.isEmpty()||p.recipientIds.contains(phoneId))){
            PickupPlace group=groups.get(p.group());if(group==null){group=new PickupPlace(p.group(),p.location());groups.put(p.group(),group);}group.count++;
        }
        return new java.util.ArrayList<>(groups.values());
    }
    static String pickupPhoneId(FeedData.Parcel p,java.util.List<FeedData.Phone> phones){
        if(p.ownerConflict||p.recipientIds.size()!=1)return "";String id=p.recipientIds.get(0);for(FeedData.Phone phone:phones)if(phone.id.equals(id))return id;return "";
    }
    static int pickupPhoneRank(FeedData.Parcel p,java.util.List<FeedData.Phone> phones){String id=pickupPhoneId(p,phones);for(int i=0;i<phones.size();i++)if(phones.get(i).id.equals(id))return i;return phones.size();}
    static void sortPickup(java.util.List<FeedData.Parcel> parcels,String mode,java.util.List<FeedData.Phone> phones){
        sortPickup(parcels,mode,phones,System.currentTimeMillis());
    }
    static void sortPickup(java.util.List<FeedData.Parcel> parcels,String mode,java.util.List<FeedData.Phone> phones,long now){
        String order=FeedLogic.pickupSort(mode);parcels.sort((a,b)->{
            if(order.equals("phone")){int rank=Integer.compare(pickupPhoneRank(a,phones),pickupPhoneRank(b,phones));if(rank!=0)return rank;return FeedLogic.compareCodes(a.code,b.code);}
            if(order.equals("code"))return FeedLogic.compareCodes(a.code,b.code);
            if(order.equals("deadline")){int retained=Boolean.compare(b.retained,a.retained);if(retained!=0)return retained;int due=Long.compare(lockerDeadline(a,now),lockerDeadline(b,now));if(due!=0)return due;}
            int retained=Boolean.compare(b.retained,a.retained);return retained!=0?retained:FeedLogic.compareCodes(a.code,b.code);
        }); // List.sort is stable: equivalent numeric codes (including leading zeroes) retain feed order.
    }
    static boolean currentLockerSource(FeedData.Parcel p){for(JSONObject source:p.sources)if(FeedData.text(source,"provider").equals("fengchao")&&Boolean.FALSE.equals(source.opt("absent"))&&FeedData.text(source,"status").equals("pending"))return true;return false;}
    static long lockerDeadline(FeedData.Parcel p,long now){return currentPickup(p)&&currentLockerSource(p)&&p.lockerTiming!=null?p.lockerTiming.referenceDeadline(now):Long.MAX_VALUE;}
    static String logisticsDisplay(FeedData.Parcel p){return FeedLogic.logisticsDisplayKind(p.status,p.logisticsDisplayDeclared,p.logisticsDisplayKind,p.querySuspended);}
    static boolean logisticsContext(FeedData.Parcel p,String place,String phone){return FeedLogic.logisticsContextMatches(place,p.group(),phone,p.recipientIds);}
    static java.util.Map<String,RefreshChanges.Entry> changeEntries(FeedData data){
        if(data==null)return null;java.util.Map<String,RefreshChanges.Entry> result=new java.util.LinkedHashMap<>();
        for(FeedData.Parcel p:data.parcels){FeedData.Event event=p.currentEvent();String business=p.status+"\n"+p.code+"\n"+p.tracking+"\n"+p.carrier+"\n"+p.retained+"\n"+(event==null?p.statusText:event.time+"\n"+event.text);result.put(p.id,new RefreshChanges.Entry(currentPickup(p),p.status.equals("collected")&&!p.manualCollected,p.manualCollected,business));}
        return result;
    }
    static java.util.List<FeedData.AttentionItem> attentionItems(FeedData data){
        if(data==null)return new java.util.ArrayList<>();if(data.attention!=null)return data.attention.items;java.util.List<FeedData.AttentionItem> result=new java.util.ArrayList<>();
        for(JSONObject account:data.accounts){LoginState login=loginState(account);if(!queryAccountEnabled(account)||!login.kind.matches("expired|verification"))continue;String id=account.optString("id","");int pending=0,transit=0;for(FeedData.Parcel p:data.parcels){boolean linked=false;for(JSONObject source:p.sources)if(id.equals(source.optString("account_id",""))&&!id.isEmpty())linked=true;if(linked){if(currentPickup(p))pending++;else if(p.status.equals("in_transit")&&!p.absent&&!p.manualCollected)transit++;}}
            try{String kind=login.kind.equals("expired")?"login":"verification";result.add(new FeedData.AttentionItem(new JSONObject().put("account_id",id).put("kind",kind).put("tone",kind.equals("login")?"danger":"warning").put("title",login.label).put("reason","旧清单仅提供明确登录或验证状态；请完成官方处理后继续查询，未显示的包裹仍可能需要补查。").put("impact",pending>0?"pickup":"coverage").put("action",kind.equals("login")?"login":"verify").put("pending_count",pending).put("in_transit_count",transit).put("covered_count",0).put("last_attempt",account.optString("last_attempt","")).put("last_success",account.optString("last_success",""))));}catch(Exception ignored){}
        }return result;
    }
    static int pickupAttentionCount(FeedData data){if(data==null)return 0;if(data.attention!=null)return data.attention.pickupCount;int count=0;for(FeedData.AttentionItem item:attentionItems(data))if(item.impact.equals("pickup"))count++;return count;}
    static boolean logisticsState(FeedData.Parcel p, String state) {
        if ("all".equals(state)) return true;
        if ("archive".equals(state)) return "history".equals(logisticsDisplay(p))&&!p.manualCollected;
        if ("awaiting".equals(state)) return "order".equals(logisticsDisplay(p))&&!p.manualCollected;
        if ("in_transit".equals(state)) return "current".equals(logisticsDisplay(p))&&!p.manualCollected;
        if ("history".equals(state)) return pickupRecord(p);
        if ("pending".equals(state)) return currentPickup(p);
        if ("collected".equals(state)) return "collected".equals(p.status) || p.manualCollected;
        if ("other".equals(state)) return pickupAction(p).equals("review")||!p.historical() && !p.absent && !p.manualCollected && !"pending".equals(p.status) && !"collected".equals(p.status) && !"in_transit".equals(p.status);
        return state.equals(p.status) && !p.absent && !p.manualCollected;
    }
    static boolean matches(FeedData.Parcel p, String query) {
        String q=query.trim().toLowerCase(Locale.ROOT); if(q.isEmpty())return true;
        String value=p.title+" "+p.tracking+" "+p.carrier+" "+p.owner+" "+p.phone+" "+p.fullPhone+" "+p.location+" "+p.code;
        for(FeedData.Event e:p.events)value+=" "+e.text;
        return value.toLowerCase(Locale.ROOT).contains(q);
    }
    static String platform(String provider){return "pinduoduo".equals(provider)?"pdd":provider;}
    /** Authorization state is independent of query completeness or connectivity. */
    static final class LoginState {
        final String kind,label,tone;
        LoginState(String kind){
            this.kind=kind;
            switch(kind){
                case "authenticated":label="已登录";tone="success";break;
                case "expired":label="登录失效";tone="danger";break;
                case "verification":label="需要验证";tone="warning";break;
                case "unconnected":label="未登录";tone="muted";break;
                default:label="异常";tone="warning";break;
            }
        }
        boolean issue(){return kind.matches("expired|verification|unconfirmed");}
        int rank(){return kind.equals("expired")?100:kind.equals("verification")?90:kind.equals("unconfirmed")?80:kind.equals("unconnected")?-1:0;}
    }
    static LoginState loginState(JSONObject account){
        if(account==null)return new LoginState("unconnected");
        Object credentials=account.opt("has_credentials");
        if(Boolean.FALSE.equals(credentials)||credentials instanceof Number&&((Number)credentials).doubleValue()==0d)return new LoginState("unconnected");
        if(!Boolean.TRUE.equals(credentials)&&!(credentials instanceof Number&&((Number)credentials).doubleValue()==1d))return new LoginState("unconfirmed");
        String status=FeedData.text(account,"status");
        if(status.matches("verification|verification_required"))return new LoginState("verification");
        if(status.matches("auth|auth_expired|authentication|auth_required|expired|login_required|unauthorized"))return new LoginState("expired");
        JSONObject declared=account.optJSONObject("login_state");
        String kind=declared==null?"":FeedData.text(declared,"kind");
        // Rebuild every visible label and tone from the closed contract. Do not
        // render an arbitrary server label as a platform button or a diagnosis.
        if(kind.matches("unconnected|authenticated|expired|verification|unconfirmed"))return new LoginState(kind);
        if(status.matches("ready|success"))kind="authenticated";
        else kind="unconfirmed";
        return new LoginState(kind);
    }
    static final class LoginSummary {
        final int total,authenticated;
        final LoginState attention;
        final String label,detail;
        LoginSummary(java.util.List<JSONObject> accounts){
            total=accounts.size();int ready=0,expired=0,verification=0,unknown=0,unconnected=0;LoginState chosen=new LoginState("unconnected");
            for(JSONObject account:accounts){LoginState state=loginState(account);if(state.rank()>chosen.rank())chosen=state;switch(state.kind){case "authenticated":ready++;break;case "expired":expired++;break;case "verification":verification++;break;case "unconfirmed":unknown++;break;default:unconnected++;}}
            authenticated=ready;attention=chosen;
            label=total>1?ready+"/"+total+" 已登录":chosen.label;
            java.util.List<String> notes=new java.util.ArrayList<>();
            if(total>1){if(expired>0)notes.add(expired+" 登录失效");if(verification>0)notes.add(verification+" 需要验证");if(unknown>0)notes.add(unknown+" 异常");if(unconnected>0)notes.add(unconnected+" 未登录");}
            detail=String.join(" · ",notes);
        }
    }
    static String loginAction(LoginState state){return state.kind.equals("expired")?"家庭 Wi-Fi 重新登录":state.kind.equals("verification")?"家庭 Wi-Fi 完成验证":state.kind.equals("unconnected")?"家庭 Wi-Fi 登录账号":state.kind.equals("unconfirmed")?"家庭 Wi-Fi 核对登录":"家庭 Wi-Fi 管理登录";}
    static final class Health {
        final String kind,label,tone,reason,action;
        Health(String k,String l,String t,String r,String a){kind=k;label=l;tone=t;reason=r;action=a;}
        boolean issue(){return tone.equals("warning")||tone.equals("danger");}
        boolean login(){return kind.equals("auth")||kind.equals("verification");}
    }
    static boolean familyQueryFailure(JSONObject account){return account!=null&&account.optBoolean("enabled",true)&&FeedLogic.familyQueryFailureKind(health(account).kind);}
    static boolean queryAccountEnabled(JSONObject account){if(account==null)return false;Object value=account.opt("enabled");return Boolean.TRUE.equals(value)||value instanceof Number&&((Number)value).doubleValue()==1d;}
    static List<JSONObject> activeQueryAccounts(List<JSONObject> accounts){List<JSONObject> result=new ArrayList<>();for(JSONObject account:accounts)if(queryAccountEnabled(account))result.add(account);return result;}
    static List<JSONObject> pausedQueryAccounts(List<JSONObject> accounts){List<JSONObject> result=new ArrayList<>();for(JSONObject account:accounts)if(account!=null&&!queryAccountEnabled(account))result.add(account);return result;}
    static boolean familyNeedsAttention(JSONObject account){return queryAccountEnabled(account)&&(loginState(account).issue()||familyQueryFailure(account));}
    static String familyQueryLabel(List<JSONObject> accounts){int count=0;String kind="",provider="";for(JSONObject account:accounts)if(familyQueryFailure(account)){count++;kind=health(account).kind;provider=platform(account.optString("provider",""));}return FeedLogic.familyQueryFailureLabel(provider,kind,count);}
    static Health health(JSONObject a){
        if(a==null)return fallback("unconnected","");
        JSONObject h=a.optJSONObject("query_health");
        if(h!=null){String k=FeedData.text(h,"kind"),l=FeedData.text(h,"label"),t=FeedData.text(h,"tone"),r=FeedData.text(h,"reason"),act=FeedData.text(h,"action");
            if(k.matches("ready|partial|auth|verification|rate_limit|network|upstream|invalid_response|waiting|syncing|paused|unconnected|unknown")&&t.matches("success|info|warning|danger|muted")&&!l.isEmpty()&&l.length()<=100&&r.length()<=4000&&act.length()<=2000)return new Health(k,l,t,r,act);
        }
        String s=a.optString("status","");String k="unknown";
        if(a.has("enabled")&&!a.optBoolean("enabled",true))k="paused";
        else if(s.matches("verification|verification_required"))k="verification";
        else if(s.matches("auth|auth_expired|authentication|auth_required|expired|login_required|unauthorized"))k="auth";
        else if((a.has("has_credentials")&&!a.optBoolean("has_credentials",false))||s.matches("new|disconnected|unconnected|needs_login"))k="unconnected";
        else if(s.matches("ready|success"))k="ready";
        else if(s.matches("partial|incomplete|pagination"))k="partial";
        else if(s.matches("rate_limit|rate_limited"))k="rate_limit";
        else if(s.matches("network|network_error|timeout"))k="network";
        else if(s.matches("upstream|upstream_error|error|unavailable|unsupported|config|invalid_input"))k="upstream";
        else if(s.matches("schema|protocol|invalid_response|parse_error"))k="invalid_response";
        else if(s.equals("syncing"))k="syncing";
        else if(s.matches("connected|waiting|pending")||(s.isEmpty()&&a.optBoolean("has_credentials",false)))k="waiting";
        return fallback(k,a.optString("message",""));
    }
    static Health fallback(String kind,String reason){
        String label="状态未知",tone="warning",explanation="平台尚未提供明确查询结果。",action="稍后更新清单，查看查询记录。";
        switch(kind){
            case "ready":label="查询正常";tone="success";explanation="本次查询正常完成。";action="无需重新登录。";break;
            case "partial":label="部分记录";tone="warning";explanation="本次分页或部分订单详情未完整取得，已有记录保留。";action="稍后自动重试；当前仅代表查到的部分记录，无需因此重新登录。";break;
            case "auth":label="需重新登录";tone="danger";explanation="平台明确要求重新授权。";action="连接家庭 Wi-Fi，在平台官方流程重新登录。";break;
            case "verification":label="需要验证";tone="danger";explanation="平台要求额外验证。";action="连接家庭 Wi-Fi，在官方页面完成验证。";break;
            case "rate_limit":label="请求受限";tone="warning";explanation="平台暂时限制查询频率。";action="等待自动退避后重试，避免连续查询。";break;
            case "network":label="网络失败";tone="warning";explanation="本次无法连接平台，已有记录保留。";action="稍后自动重试；持续失败时检查 NAS 网络。";break;
            case "upstream":label="查询失败";tone="warning";explanation="平台返回业务错误，保留上次成功数据。";action="稍后自动重试；这不代表登录已失效。";break;
            case "invalid_response":label="解析失败";tone="warning";explanation="平台返回内容暂不符合预期，已有记录保留。";action="稍后重试；持续失败时检查接口适配。";break;
            case "waiting":label="等待查询";tone="info";explanation="授权已保存，等待下一轮查询。";action="等待计划查询或手动查询。";break;
            case "syncing":label="正在查询";tone="info";explanation="NAS 正在向平台查询。";action="等待本轮完成。";break;
            case "paused":label="已暂停";tone="muted";explanation="此账号的自动查询已暂停。";action="在家庭管理页查看暂停原因。";break;
            case "unconnected":label="未连接";tone="muted";explanation="此号码暂未登记独立平台授权，亲友覆盖另计。";action="如需独立接入，连接家庭 Wi-Fi 后登录平台。";break;
        }
        return new Health(kind,label,tone,kind.equals("paused")||kind.equals("unconnected")||reason==null||reason.trim().isEmpty()?explanation:reason,action);
    }
    static String accountState(JSONObject a){return loginState(a).label;}
    static boolean connected(JSONObject a){return loginState(a).kind.equals("authenticated");}
}

