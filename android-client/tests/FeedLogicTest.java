package com.familyparcel.app;

import java.util.Arrays;
import java.util.ArrayList;
import java.util.List;

public final class FeedLogicTest {
    static int checks;
    static final class ScopeFixture {
        String accountProvider="pdd",login="authenticated",accountStatus="partial",parent="partial",sourceProvider="pdd",scope="assistant_pickup",scopeStatus="ready",success="2026-10-26T12:34:56+00:00";
        boolean enabled=true,sourceEnabled=true,present=true,currentScope=true;
        boolean ready(){return FeedLogic.assistantPickupSourceReady(accountProvider,enabled,login,accountStatus,parent,sourceProvider,scope,sourceEnabled,present,scopeStatus,success,currentScope);}
    }
    static void check(boolean value,String label){checks++;if(!value)throw new AssertionError(label);}
    static double luminance(int color){double[] channels={((color>>16)&255)/255d,((color>>8)&255)/255d,(color&255)/255d};for(int i=0;i<3;i++)channels[i]=channels[i]<=.04045?channels[i]/12.92:Math.pow((channels[i]+.055)/1.055,2.4);return .2126*channels[0]+.7152*channels[1]+.0722*channels[2];}
    static double contrast(int a,int b){double x=luminance(a),y=luminance(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);}
    public static void main(String[] args)throws Exception{
        // Synthetic fixtures only; none of these are real household accounts or parcel records.
        check(new ScopeFixture().ready(),"current authenticated pickup scope is healthy independently from partial receive");
        for(String kind:new String[]{"auth","verification","network","upstream","invalid_response","rate_limit","syncing","waiting"}){ScopeFixture f=new ScopeFixture();f.parent=kind;check(!f.ready(),"global query failure cannot be hidden by a cached pickup scope: "+kind);}
        for(String state:new String[]{"auth_expired","verification","network_error","schema","paused","syncing"}){ScopeFixture f=new ScopeFixture();f.accountStatus=state;check(!f.ready(),"raw account failure cannot be hidden by supplied query health: "+state);}
        for(String state:new String[]{"unconfirmed","expired","verification","unconnected"}){ScopeFixture f=new ScopeFixture();f.login=state;check(!f.ready(),"successful scope cannot invent account authentication: "+state);}
        for(String stamp:new String[]{"","yesterday","2026-10-26 12:34:56","2026-13-26T12:34:56Z","1999-10-26T12:34:56Z"}){ScopeFixture f=new ScopeFixture();f.success=stamp;check(!f.ready(),"scope needs its own valid absolute query time: "+stamp);}
        ScopeFixture f=new ScopeFixture();f.enabled=false;check(!f.ready(),"paused account has no successful source override");f=new ScopeFixture();f.sourceEnabled=false;check(!f.ready(),"paused scope has no successful source override");f=new ScopeFixture();f.present=false;check(!f.ready(),"absent source is not current pickup evidence");f=new ScopeFixture();f.currentScope=false;check(!f.ready(),"stale or duplicate account scope cannot override partial");f=new ScopeFixture();f.scopeStatus="partial";check(!f.ready(),"partial pickup is still partial");f=new ScopeFixture();f.scope="assistant_receive";check(!f.ready(),"receive scope never claims pickup success");f=new ScopeFixture();f.sourceProvider="jd";check(!f.ready(),"another platform cannot borrow pickup success");f=new ScopeFixture();f.accountProvider="jd";check(!f.ready(),"another account platform cannot borrow pickup success");
        check(FeedLogic.queryCoverageText(true).contains("首屏，非全量")&&FeedLogic.queryCoverageText(true).contains("独立京东快递 App 的亲友清单尚未接入"),"assistant selection describes its actual limited scope without claiming JD friend coverage");
        check(FeedLogic.queryCoverageText(false).contains("京东、拼多多目前查询主号购物订单"),"legacy data keeps legacy coverage statement");
        check(FeedLogic.pickupCodeSourceMatches("pending",true,true,"SYNTHETIC-CODE"," SYNTHETIC-CODE "),"current authority must return the actual displayed code");
        for(String state:new String[]{"collected","unknown","in_transit","exception"})check(!FeedLogic.pickupCodeSourceMatches(state,true,true,"SYNTHETIC-CODE","SYNTHETIC-CODE"),"nonpending code source cannot be a pickup authority: "+state);
        check(!FeedLogic.pickupCodeSourceMatches("pending",false,true,"SYNTHETIC-CODE","SYNTHETIC-CODE"),"absent code source cannot be authority");check(!FeedLogic.pickupCodeSourceMatches("pending",true,false,"SYNTHETIC-CODE","SYNTHETIC-CODE"),"ineligible code source cannot be authority");check(!FeedLogic.pickupCodeSourceMatches("pending",true,true,"SYNTHETIC-CODE","SYNTHETIC-OTHER"),"another code cannot verify current code");check(!FeedLogic.pickupCodeSourceMatches("pending",true,true,"",""),"empty code cannot be verified");
        check(FeedLogic.verifiedPickupScopeSummary(true,false).equals("当前取件码已核对 · 其他收件清单仅首屏"),"receive first screen describes list coverage rather than a broken pickup detail");check(FeedLogic.verifiedPickupScopeSummary(false,true).equals("当前取件码已核对 · 其他查询范围未查全"),"other partial source has neutral scope coverage copy");check(FeedLogic.verifiedPickupScopeSummary(false,false).equals("当前取件码已核对"),"a paused old scope does not invent partial active detail");
        for(String kind:new String[]{"invalid_response","upstream","network","rate_limit","unknown"})check(FeedLogic.familyQueryFailureKind(kind),"genuine query failure visible independently from login: "+kind);
        for(String kind:new String[]{"ready","partial","waiting","syncing","paused","unconnected","auth","verification",""})check(!FeedLogic.familyQueryFailureKind(kind),"normal/partial coverage or separate authentication is not a query-failure badge: "+kind);
        check(!FeedLogic.familyQueryFailureKind(null),"absent query kind cannot invent a failure");
        check(FeedLogic.familyQueryFailureLabel("jd","invalid_response",1).equals("订单查询失败"),"JD order parser failure is explicit");
        check(FeedLogic.familyQueryFailureLabel("pdd","upstream",1).equals("订单查询失败"),"PDD order business failure is explicit");
        for(String provider:new String[]{"cainiao","fengchao"})check(FeedLogic.familyQueryFailureLabel(provider,"invalid_response",1).equals("包裹查询失败"),"parcel platform never described as shopping orders: "+provider);
        check(FeedLogic.familyQueryFailureLabel("jd","network",1).equals("网络连接失败"),"network cause distinct from auth");
        check(FeedLogic.familyQueryFailureLabel("jd","rate_limit",1).equals("查询受限"),"rate limit distinct from auth");
        check(FeedLogic.familyQueryFailureLabel("jd","unknown",1).equals("查询状态未确认"),"unknown does not claim expired login");
        check(FeedLogic.familyQueryFailureLabel("jd","network",2).equals("2 个账号查询异常"),"multi-account failure count does not apply worst status to all");
        check(FeedLogic.familyQueryFailureLabel("jd","ready",0).isEmpty(),"verified recent empty ready has no failure badge");
        check(FeedLogic.snapshotConfirms("job-a","job-a","completed"),"matching terminal feed confirms snapshot");
        check(FeedLogic.snapshotConfirms("job-a","job-a","failed"),"failed terminal may contain final partial snapshot");
        check(!FeedLogic.snapshotConfirms("job-a","job-b","completed"),"unrelated terminal never confirms awaited snapshot");
        check(!FeedLogic.snapshotConfirms("job-a","job-a","running"),"matching running export not final snapshot");
        check(!FeedLogic.snapshotConfirms("","","completed"),"empty identity cannot confirm snapshot");
        check(FeedLogic.snapshotRetryMillis(1,true)==2000&&FeedLogic.snapshotRetryMillis(2,true)==4000,"LAN snapshot retry backoff");
        check(FeedLogic.snapshotRetryMillis(1,false)==5000&&FeedLogic.snapshotRetryMillis(2,false)==10000&&FeedLogic.snapshotRetryMillis(10,false)==20000,"FN full snapshot retry stays bounded and backs off");
        check(FeedLogic.snapshotRegresses("2026-10-24T03:01:00Z","2026-10-24T03:00:00Z","a","running","b","completed"),"older export cannot overwrite newer snapshot");
        check(!FeedLogic.snapshotRegresses("2026-10-24T03:01:00Z","2026-10-24T03:01:00Z","a","running","a","completed"),"equal-second valid update accepted");
        check(FeedLogic.snapshotRegresses("2026-10-24T03:01:00Z","2026-10-24T03:02:00Z","a","completed","a","running"),"same job terminal never rolls back to running");
        check(!FeedLogic.snapshotRegresses("2026-10-24T03:01:00Z","2026-10-24T03:02:00Z","a","completed","b","running"),"later different job is ordinary fresh snapshot");
        check(!FeedLogic.snapshotRegresses("unknown","unknown","","","",""),"unparseable time alone does not invent chronology");
        check(!UpdatePolicy.shouldCheck(900000,0,0,12,false),"unpaired app does not auto check");
        check(UpdatePolicy.shouldCheck(900000,899000,11,12,true),"fresh app upgrade automatically checks even after recent old version");
        check(UpdatePolicy.shouldCheck(900000,0,12,12,true),"first connected launch checks");
        check(!UpdatePolicy.shouldCheck(900000,899000,12,12,true),"resume checks throttled");
        check(UpdatePolicy.shouldCheck(900000,599999,12,12,true),"foreground check after reasonable interval");
        check(UpdatePolicy.shouldCheck(900000,900001,12,12,true),"clock moved backwards can recover");
        check(UpdatePolicy.shouldPrompt(13,12,0,false),"newer trusted version prompts");
        check(!UpdatePolicy.shouldPrompt(13,12,13,false),"same offered version never auto nags");
        check(UpdatePolicy.shouldPrompt(13,12,13,true),"manual can revisit postponed update");
        check(UpdatePolicy.shouldPrompt(14,12,13,false),"later version can prompt once");
        check(!UpdatePolicy.shouldPrompt(12,12,0,true),"same installed version no update prompt");
        check(!UpdatePolicy.shouldPrompt(11,12,0,true),"downgrade no update prompt");
        check("139••••0011".equals(FeedLogic.maskPhone("13900000011")),"mask phone");
        check("13900000011".equals(FeedLogic.displayPhone("13900000011","139****0011",true)),"reveal exact registered phone");
        check("139••••0011".equals(FeedLogic.displayPhone("13900000011","",false)),"mask full phone");
        check("尾号0011".equals(FeedLogic.displayPhone("","尾号0011",true)),"no suffix guessing");
        check(!FeedLogic.validPhone("123"),"short phone invalid");
        check("号码待核对".equals(FeedLogic.displayPhone("","",true)),"unknown no number");
        List<String> codes=new ArrayList<>(Arrays.asList("5-2-3","5-1-4","4-2-7","1-3-5","5-10-1","5-2-11",""));
        codes.sort(FeedLogic::compareCodes);
        check(codes.equals(Arrays.asList("1-3-5","4-2-7","5-1-4","5-2-3","5-2-11","5-10-1","")),"three-part numerical sorting");
        check(FeedLogic.compareCodes("9000000000000000000000000","8000000000000000000000000")>0,"no integer overflow");
        check(FeedLogic.compareCodes("005-01","5-1")==0,"leading zero stable equivalent");
        check("locker".equals(FeedLogic.typeOfLocation("","测试快递柜")),"locker");
        check("station".equals(FeedLogic.typeOfLocation("","测试妈妈站")),"station");
        check("other".equals(FeedLogic.typeOfLocation("","测试水果店")),"no fabricated station type");
        check("locker".equals(FeedLogic.typeOfLocation("fengchao","")),"source cabinet fallback");
        for(String host:Arrays.asList("10.0.2.2","192.168.1.20","172.16.1.1","172.31.255.255","127.0.0.1","localhost"))check(!FeedLogic.safeEndpoint("http://"+host+"/api/mobile-feed").isEmpty(),"allow private cleartext "+host);
        for(String host:Arrays.asList("8.8.8.8","172.32.1.1","192.168.1.999","192.168.1.1.example.com","example.com"))check(FeedLogic.safeEndpoint("http://"+host+"/feed").isEmpty(),"reject public cleartext "+host);
        for(String url:Arrays.asList("https://u:p@example.com/feed","javascript:alert(1)","file:///a","content://foo/a","https://example.com/feed#fragment"))check(FeedLogic.safeEndpoint(url).isEmpty(),"reject unsafe URL");
        check(!FeedLogic.safeEndpoint("https://example.com/parcel.json?q=a").isEmpty(),"ordinary validated HTTPS");
        check(FeedLogic.safeError("network").contains("保留"),"failure states preserve prior parcels");
        check(FeedLogic.statusLabel("pending").contains("本人"),"station delivered not personal pickup");
        check(FeedLogic.statusLabel("nonsense").contains("核对"),"unknown never delivered");
        check(FeedLogic.historicalPending("pending","2026-08-01 12:00:00",java.time.Instant.parse("2026-10-22T04:00:00Z")),"older pending separate from current pickup");
        check(!FeedLogic.historicalPending("pending","2026-10-21 12:00:00",java.time.Instant.parse("2026-10-22T04:00:00Z")),"current pending remains active");
        check(!FeedLogic.historicalPending("pending","时间未提供",java.time.Instant.parse("2026-10-22T04:00:00Z")),"unknown time not invented as historical");
        check("10-22 09:00:00 — 09:05:00".equals(FeedLogic.queryTimeRange(Arrays.asList("2026-10-22T01:05:00Z","2026-10-22T01:00:00Z"))),"provider actual query range Beijing");
        check("尚未成功查询".equals(FeedLogic.queryTimeRange(Arrays.asList("","not-a-time"))),"missing query time distinct from snapshot generation");
        check(FeedLogic.pollSeconds(true,true)==3,"explicit local job polls progress");
        check(FeedLogic.pollSeconds(true,false)==90,"remote fallback never polls megabyte snapshot every three seconds");
        check(FeedLogic.pollSeconds(false,true)==30,"ordinary foreground local reads are light");
        check(FeedLogic.queryIssue("partial")&&!FeedLogic.queryIssue("syncing"),"partial query remains visible separately from in progress");
        check("本人确认已取".equals(FeedLogic.statusLabel("collected",true)),"manual collection labelled independently from platform receipt");
        RefreshCommand command=new RefreshCommand("00000000000000000000000000000000","11111111111111111111111111111111",1792670400L,"2222222222222222","ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopq");
        check(command.signature.equals("49a093e18800004012fab1ef04c619c0480ec0a24d39aff1958621a74effdbde"),"shared HMAC vector uses ASCII key without base64 decoding");
        check(command.bytes().length<2048&&command.filename().equals("refresh-00000000000000000000000000000000.json"),"only bounded refresh command filename");
        check(!RefreshCommand.canonical(command.id,command.deviceId,command.issuedAt,command.keyId).endsWith("\n"),"canonical has no trailing newline");
        java.util.List<String> original=java.util.Arrays.asList("phone-a","phone-b","phone-c");
        check(PhoneOrderLogic.move(original,"phone-c",0).equals(java.util.Arrays.asList("phone-c","phone-a","phone-b")),"explicit top draft preserves all other members");
        check(PhoneOrderLogic.move(original,"phone-a",1).equals(java.util.Arrays.asList("phone-b","phone-a","phone-c")),"down draft moves only selected row");
        check(PhoneOrderLogic.move(original,"phone-a",-1).equals(original)&&PhoneOrderLogic.move(original,"phone-c",999).equals(original),"boundary moves are no-ops");
        check(original.equals(java.util.Arrays.asList("phone-a","phone-b","phone-c")),"editing never mutates an authoritative snapshot");
        check(!PhoneOrderLogic.validIds(java.util.Arrays.asList("phone-a","phone-a"))&&!PhoneOrderLogic.validIds(java.util.Arrays.asList("../other")),"duplicate and invalid IDs rejected");
        check(PhoneOrderLogic.sameMembers(original,java.util.Arrays.asList("phone-c","phone-a","phone-b"))&&!PhoneOrderLogic.sameMembers(original,java.util.Arrays.asList("phone-a","phone-b")),"new or removed family member cannot be silently omitted");
        check(PhoneOrderLogic.mode("pending_desc")&&!PhoneOrderLogic.mode("random")&&PhoneOrderLogic.label("name_asc").equals("称呼"),"closed sorting modes only");
        java.time.Instant now=java.time.Instant.parse("2026-10-24T04:00:00Z");
        check(FeedLogic.historicalEvents("pending",Arrays.asList("2026-03-10 10:00:00"),now),"all old real events fold historical");
        check(!FeedLogic.historicalEvents("pending",Arrays.asList("2026-03-10 10:00:00","2026-10-24 11:00"),now),"newest event determines current pickup");
        check(!FeedLogic.historicalEvents("pending",Arrays.asList("2026-03-10 10:00:00","日期未提供"),now),"undated event never hides current pickup");
        check(!FeedLogic.historicalEvents("pending",new ArrayList<>(),now),"no event dates never use old snapshot date");
        check(FeedLogic.transportInstant("2026-10-24 12:00").equals(now),"domestic trace without zone is Beijing");
        check(FeedLogic.transportInstant("2026-10-24T12:00:00+0800").equals(now),"explicit compact offset accepted");
        check(FeedLogic.transportInstant(String.valueOf(now.toEpochMilli())).equals(now)&&FeedLogic.transportInstant(String.valueOf(now.getEpochSecond())).equals(now),"seconds and milliseconds epochs");
        check(FeedLogic.transportInstant("2026-02-30 12:00")==null&&FeedLogic.transportInstant("昨天12:00")==null&&FeedLogic.transportInstant("1999-10-24 12:00")==null,"invalid and relative dates remain unknown");
        check(FeedLogic.locationKey("nas-group","different alias").equals("nas-group"),"NAS group ID overrides venue wording");
        check(FeedLogic.locationKey("","").equals("取件地点待补充"),"unknown venue stays separate");
        check(FeedLogic.pickupSort("phone").equals("phone")&&FeedLogic.pickupSort("unknown").equals("default"),"closed local pickup sorting preferences");
        List<String> equivalent=new ArrayList<>(Arrays.asList("5-02-3","5-2-3","4-2-7","5-10-1"));equivalent.sort(FeedLogic::compareCodes);
        check(equivalent.equals(Arrays.asList("4-2-7","5-02-3","5-2-3","5-10-1")),"numeric leading-zero ties preserve source order");
        check(VisualStyle.page("pickup")==VisualStyle.PEACH&&VisualStyle.page("family")==VisualStyle.LILAC&&VisualStyle.page("mine")==VisualStyle.MINT,"four pages use fixed semantic tints");
        check(VisualStyle.venue("same-nas-group")==VisualStyle.venue(new String("same-nas-group")),"venue tint stable for identical NAS group");
        check(VisualStyle.text(VisualStyle.TEAL,14)==VisualStyle.DEEP_TEAL&&VisualStyle.text(VisualStyle.TEAL,28)==VisualStyle.TEAL,"small text uses deep ink while large code retains teal");
        for(int fill:new int[]{VisualStyle.CANVAS,VisualStyle.PEACH,VisualStyle.MINT,VisualStyle.LILAC,VisualStyle.BLUE}){
            check(contrast(VisualStyle.INK,fill)>=7,"primary text contrast on page tint");check(contrast(VisualStyle.MUTED,fill)>=4.5,"secondary text contrast on every page tint");check(contrast(VisualStyle.text(VisualStyle.TEAL,14),fill)>=4.5,"small accent text contrast on page tint");
        }
        check(contrast(0xFFFFFFFF,VisualStyle.TEAL)>=4.5&&contrast(VisualStyle.RED,VisualStyle.RED_FILL)>=4.5,"selected buttons and retained warning meet contrast");
        java.time.Instant midnight=java.time.Instant.parse("2026-10-24T16:02:00Z");
        check(FeedLogic.completionDay(midnight).equals("2026-10-25"),"completion day is Beijing across UTC midnight");
        check(FeedLogic.completionGroup("2026-10-25",midnight).startsWith("今天")&&FeedLogic.completionGroup("2026-10-24",midnight).startsWith("昨天"),"today and yesterday use Beijing calendar");
        check(FeedLogic.completionGroup("2026-09-30",midnight).equals("2026-09-30")&&FeedLogic.completionGroup("",midnight).equals("日期待确认"),"older date explicit and absent date remains unknown");
        check(FeedLogic.completionDay(FeedLogic.transportInstant("2026-10-24T16:01:00Z")).equals(FeedLogic.completionDay(FeedLogic.transportInstant("2026-10-25 00:01:00"))),"equivalent source formats group same day");
        for(String text:new String[]{"合成：快件已送达","合成：配送完成","合成：派送成功","合成：已投递","合成：已派送至本人","合成：签收成功","合成：本人已从柜机取走"})check(FeedLogic.completionNode(text,"","","",false),"physical completion date evidence "+text);
        for(String text:new String[]{"合成：尚未签收","合成：未能送达","合成：预计明天配送完成","合成：配送尚未完成","合成：快递员已取出，继续派送","合成：已送达合成配送站","合成：已到达合成配送站","合成：配送完成，暂存柜机等待领取","合成：已送达合成驿站，请自提","合成：订单已完成","合成：已投递合成快递柜"})check(!FeedLogic.completionNode(text,"DELIVERED","source","",false),"negative/business/inventory cannot fabricate completion date "+text);
        check(!FeedLogic.completionNode("合成：快件已签收","已签收","source","unmatched_lifecycle",false),"other lifecycle cannot supply completion day");
        check(!FeedLogic.completionNode("合成：平台结果更新","已签收","derived","",false)&&FeedLogic.completionNode("合成：平台结果更新","已签收","source","",false),"only actual source stage can supply fallback date");
        check(!FeedLogic.completionNode("合成：已签收","已签收","source","",true)&&FeedLogic.completionNode("合成：本人已取走","","","",true),"missing native pickup time cannot become old proxy signature date");
        check(!FeedLogic.completionNode("合成：已由门卫签收","已签收","source","",false)&&!FeedLogic.completionNode("合成：快件已由代理人签收","已签收","source","",false),"explicit proxy receipt cannot supply actual completion date");
        check(!FeedLogic.completionNode("合成：已取件","","","",true),"unattributed courier-style pickup is not a native pickup timestamp");
        check(FeedLogic.completionNode("合成：您已从快递员处取走包裹","","","",true),"explicit recipient may pick up from courier");
        check(!FeedLogic.completionNode("合成：平台结果已更新","已取件","source","",false),"bare carrier pickup label is not completion date");
        check(!FeedLogic.completionNode("合成：快件已签收","待取件","source","",false),"actual waiting source stage blocks generic signature fallback date");
        check(FeedLogic.pickupAction("pending",false,false,"01-2-003",false,true,"ready",false).equals("ready"),"server current inventory with actual code is actionable");
        check(FeedLogic.pickupAction("pending",false,false,"",false,true,"ready",false).equals("review"),"ready without code is a contradictory contract");
        check(FeedLogic.pickupAction("pending",false,false,"01-2-003",false,true,"code_missing",false).equals("review"),"code_missing cannot carry an old top code");
        check(FeedLogic.pickupAction("pending",false,false,"",false,true,"code_missing",false).equals("code_missing"),"current inventory without code is not a collected inference");
        for(String kind:new String[]{"ready","code_missing","review","records_only","none","future"}){
            for(String status:new String[]{"collected","in_transit","exception","unknown",""})check(FeedLogic.pickupAction(status,false,false,"01-2-003",true,true,kind,true).equals(kind.equals("review")?"review":"none"),"only explicit server review can accompany physical non-pending state");
            check(FeedLogic.pickupAction("pending",true,false,"01-2-003",false,true,kind,false).equals(kind.equals("review")?"review":kind.equals("records_only")?"records_only":"none"),"absence never proves waiting; explicit server history or review remains visible");
            check(FeedLogic.pickupAction("pending",false,true,"01-2-003",false,true,kind,false).equals(kind.equals("review")?"review":"none"),"manual collection never becomes ready but explicit review remains visible");
            check(FeedLogic.pickupAction("pending",false,false,"01-2-003",true,true,kind,false).equals("review"),"actual conflict is review and never pickup count");
        }
        for(String code:new String[]{""," ","NEEDSMS"," need_sms ","null","None","unknown","undefined","--","暂无","无","待获取","0","-1","true","false",null}){
            check(!FeedLogic.usablePickupCode(code),"placeholder is not a pickup code");
            check(FeedLogic.pickupAction("pending",false,false,code,false,true,"ready",false).equals("review"),"placeholder cannot satisfy ready DTO");
            check(FeedLogic.pickupAction("pending",false,false,code,false,true,"code_missing",false).equals("code_missing"),"strong inventory remains visible without usable code");
        }
        for(String code:new String[]{"1-2-3","01-02-003","000001","9","A-001"}){
            check(FeedLogic.usablePickupCode(code),"short code and leading zeros are retained");
            check(FeedLogic.pickupAction("pending",false,false,code,false,true,"ready",false).equals("ready"),"actual current code remains actionable");
            check(FeedLogic.pickupAction("pending",false,false,code,false,false,"",false).equals("review"),"legacy cache code is preserved for review rather than asserting current inventory");
            check(FeedLogic.pickupAction("pending",false,false,code,false,true,"records_only",false).equals("records_only"),"record DTO may retain historical code without becoming ready");
        }
        check(FeedLogic.pickupAction("pending",false,false,"",false,false,"",true).equals("records_only"),"legacy receipt-only record is not current stock");
        check(FeedLogic.pickupAction("pending",false,false,"",false,false,"",false).equals("review"),"unknown old status stays review");
        check(FeedLogic.pickupAction("pending",false,false,"",false,true,"future",true).equals("review"),"unknown action cannot be trusted");
        check(FeedLogic.pickupAction("pending",false,false,"",true,false,"",true).equals("review"),"malformed contract marked risky cannot borrow receipt-only fallback");
        check(FeedLogic.pickupAction("collected",false,true,"",true,true,"review",false).equals("review"),"explicit manual-confirmation versus live inventory conflict remains review, never waiting");
        check(FeedLogic.pickupAction("in_transit",false,false,"",true,true,"review",false).equals("review"),"explicit transport conflict remains discoverable outside pending");
        check(FeedLogic.pickupAction("collected",false,true,"01234567",true,true,"ready",false).equals("none"),"a ready DTO cannot bypass physical/manual gate");
        check(FeedLogic.pickupAction("collected",false,true,"01234567",true,false,"review",false).equals("none"),"malformed or absent review contract cannot fabricate non-pending review");
        check(FeedLogic.pickupAction("collected",true,true,"",true,true,"review",false).equals("review"),"explicit server risk review remains visible even for an absent manual record");
        check(FeedLogic.pickupAction("pending",true,false,"",false,true,"records_only",false).equals("records_only"),"server all-sources-removed contract remains historical records");
        check(FeedLogic.pickupAction("pending",true,false,"",false,true,"review",false).equals("review"),"server explicitly uncertain absent risk remains review rather than hidden history");
        check(FeedLogic.pickupAction("pending",true,false,"12345678",false,true,"ready",false).equals("none"),"absent code cannot become ready");
        check(FeedLogic.pickupAction("pending",true,false,"",false,true,"code_missing",false).equals("none"),"absence cannot become current stock without code");
        check(FeedLogic.pickupAction("pending",true,false,"12345678",true,false,"records_only",true).equals("none"),"legacy or malformed absent record stays conservative history");
        check(FeedLogic.pickupAction("collected",true,true,"",false,true,"records_only",false).equals("none"),"records-only cannot undo collected or manual state");
        FeedLogic.LockerTiming clock=new FeedLogic.LockerTiming("estimated","stored_at_estimate","2026-10-28T08:00:00+08:00","2026-10-29T02:00:00+08:00","","2026-10-28T08:03:00+08:00",false,"合成18小时参考，以平台为准。");long clockNow=java.time.Instant.parse("2026-10-28T12:00:00Z").toEpochMilli();
        check(clock.valid(),"native locker source times validate");check(clock.caption(clockNow).equals("入柜 10-28 08:00 · 约剩 06:00"),"native compact initial estimate");check(clock.caption(clockNow+6*3600000L).contains("参考时间已到 · 待同步"),"local zero is not platform overdue");check(!clock.caption(clockNow+7*3600000L).contains("滞留"),"local zero never fabricates retained state");
        FeedLogic.LockerTiming resetClock=new FeedLogic.LockerTiming("estimated","reset_observed_estimate",clock.stored,"2026-10-29T16:00:00+08:00","2026-10-28T22:00:00+08:00","2026-10-28T22:03:00+08:00",false,clock.message);
        check(resetClock.valid(),"controlled observed reset has a stable anchor");check(resetClock.caption(java.time.Instant.parse("2026-10-28T15:00:00Z").toEpochMilli()).contains("重置后约剩 17:00"),"reset reference uses observation anchor not original entry");check(resetClock.detail(clockNow).contains("发现时间，非实际重置时间"),"reset discovery not fabricated actual time");
        for(String bad:new String[]{"","yesterday","2026-10-28","2026-02-30T08:00:00+08:00","2026-13-28T08:00:00Z","2026-10-28T25:00:00Z"})check(!new FeedLogic.LockerTiming("estimated","stored_at_estimate",bad,clock.deadline,"",clock.observed,false,clock.message).valid(),"bad native source time rejected: "+bad);
        check(!new FeedLogic.LockerTiming("estimated","stored_at_estimate",clock.stored,"2026-10-29T03:00:00+08:00","",clock.observed,false,clock.message).valid(),"mismatched reference duration cannot claim countdown");check(!new FeedLogic.LockerTiming("estimated","reset_observed_estimate",clock.stored,clock.deadline,"",clock.observed,false,clock.message).valid(),"reset needs actual observed marker");check(!new FeedLogic.LockerTiming("estimated","stored_at_estimate",clock.stored,clock.deadline,"",clock.observed,true,clock.message).valid(),"stale source cannot provide live estimate");
        for(String[] pair:new String[][]{{"retained","platform_retained"},{"awaiting_platform","awaiting_platform"},{"unavailable","stale"}})check(new FeedLogic.LockerTiming(pair[0],pair[1],clock.stored,"","",clock.observed,pair[0].equals("unavailable"),clock.message).valid(),"native non-countdown state validates: "+pair[0]);
        check(clock.caption(java.time.Instant.parse("2026-10-27T00:00:00Z").toEpochMilli()).contains("计时待同步"),"device clock before native timestamp does not show hundreds of hours");
        check(FeedLogic.progressSnapshotDue(5000,0,0,-1),"active remote task may show first available partial snapshot");check(!FeedLogic.progressSnapshotDue(14000,5000,15,0),"progress reads bounded to ten second interval");check(FeedLogic.progressSnapshotDue(15000,5000,15,0),"newly finished source results fetched before slow order task ends");check(!FeedLogic.progressSnapshotDue(16000,5000,15,15),"same progress does not transfer full feed every poll");check(FeedLogic.progressSnapshotDue(35000,5000,15,15),"bounded fallback read for live task without progress");check(!FeedLogic.progressSnapshotDue(-1,0,1,0),"negative monotonic clock rejected");
        check(FeedLogic.manualQueryCanContinue(7,7,"synthetic-household-a","synthetic-household-a"),"capability discovery on same connection may continue one manual intent");check(!FeedLogic.manualQueryCanContinue(7,8,"synthetic-household-a","synthetic-household-a"),"re-pair generation change cancels old manual intent");check(!FeedLogic.manualQueryCanContinue(7,7,"synthetic-household-a","synthetic-household-b"),"new household connection cannot inherit old manual query");check(!FeedLogic.manualQueryCanContinue(7,7,"",""),"unbound manual intent never starts a query");
        check(FeedLogic.manualQueryRoute(7,8,"synthetic-a","synthetic-a",true,true).equals("cancel"),"changed generation cancels even when both query channels are available");check(FeedLogic.manualQueryRoute(7,7,"synthetic-a","synthetic-b",false,true).equals("cancel"),"new NAS remote capability cannot run old manual intent");check(FeedLogic.manualQueryRoute(7,7,"synthetic-a","synthetic-a",true,true).equals("local"),"same-connection local channel has priority");check(FeedLogic.manualQueryRoute(7,7,"synthetic-a","synthetic-a",false,true).equals("remote"),"newly discovered capability continues same connection intent once");check(FeedLogic.manualQueryRoute(7,7,"synthetic-a","synthetic-a",false,false).equals("unavailable"),"no query channel cannot be reported as queried");
        check(!FeedLogic.preferLocalQuery(true,true,false,false),"confirmed cellular overrides a stale LAN read channel before any POST");check(FeedLogic.preferLocalQuery(true,false,true,false),"WiFi preserves confirmed prior LAN channel");check(FeedLogic.preferLocalQuery(true,false,false,true),"ethernet does not lose a valid local route");check(FeedLogic.preferLocalQuery(true,false,false,false),"unknown or VPN/no-network does not falsely assert cellular");check(FeedLogic.preferLocalQuery(true,true,true,false),"ambiguous multi-transport retains existing local route");check(!FeedLogic.preferLocalQuery(false,false,true,false),"WiFi transport alone does not invent household LAN membership");
        check(FeedLogic.manualQueryRoute(7,7,"synthetic-a","synthetic-a",FeedLogic.preferLocalQuery(true,true,false,false),true).equals("remote"),"first click after WiFi to cellular reaches signed remote route despite old local channel");check(FeedLogic.manualQueryRoute(7,7,"synthetic-a","synthetic-a",FeedLogic.preferLocalQuery(true,true,false,false),false).equals("unavailable"),"cellular plus missing capability cannot send an unverified local request");
        check(!new FeedLogic.LockerTiming("estimated","stored_at_estimate",clock.stored,clock.deadline,clock.observed,clock.observed,false,clock.message).valid(),"a plain entry estimate cannot carry a contradictory reset marker");
        System.out.println("PASS "+checks+" native client rule checks");
    }
}
