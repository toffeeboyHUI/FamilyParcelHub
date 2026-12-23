package com.familyparcel.app;

import java.net.URI;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneId;

/** Pure, dependency-free rules used by the native client and JVM contract tests. */
public final class FeedLogic {
    private FeedLogic() {}

    /** Display-only native locker timing. Never turns an estimate into a fee or platform warning. */
    public static final class LockerTiming {
        final String kind,basis,stored,deadline,reset,observed,message;final boolean stale;
        public LockerTiming(String kind,String basis,String stored,String deadline,String reset,String observed,boolean stale,String message){this.kind=kind;this.basis=basis;this.stored=stored;this.deadline=deadline;this.reset=reset;this.observed=observed;this.stale=stale;this.message=message;}
        private static Instant stamp(String value){try{if(value==null||!value.matches("[0-9]{4}-[0-9]{2}-[0-9]{2}T.*(?:Z|[+-][0-9]{2}:[0-9]{2})"))return null;Instant t=OffsetDateTime.parse(value).toInstant();return t.isBefore(Instant.parse("2000-01-01T00:00:00Z"))||!t.isBefore(Instant.parse("2101-01-01T00:00:00Z"))?null:t;}catch(Exception ignored){return null;}}
        public boolean valid(){
            if(kind==null||basis==null||!kind.matches("estimated|retained|awaiting_platform|unavailable")||!basis.matches("stored_at_estimate|reset_observed_estimate|platform_retained|awaiting_platform|stale")||message==null||message.length()>300)return false;
            for(String value:new String[]{stored,deadline,reset,observed})if(value==null||value.length()>80||!value.isEmpty()&&stamp(value)==null)return false;
            if(kind.equals("estimated")){Instant entry=stamp(stored),due=stamp(deadline),seen=stamp(observed),anchor=basis.equals("reset_observed_estimate")?stamp(reset):entry;if(stale||!basis.matches("stored_at_estimate|reset_observed_estimate")||basis.equals("stored_at_estimate")&&!reset.isEmpty()||entry==null||anchor==null||due==null||seen==null||anchor.isBefore(entry)||anchor.isAfter(seen)||!due.equals(anchor.plusSeconds(18*3600)))return false;}
            if(kind.equals("retained")&&!basis.equals("platform_retained")||kind.equals("awaiting_platform")&&!basis.equals("awaiting_platform")||kind.equals("unavailable")&&!basis.equals("stale"))return false;
            return kind.equals("estimated")||deadline.isEmpty();
        }
        private static String shortStamp(String value){Instant t=stamp(value);return t==null?"":java.time.format.DateTimeFormatter.ofPattern("MM-dd HH:mm").withZone(ZoneId.of("Asia/Shanghai")).format(t);}
        public String caption(long now){if(!valid())return "";String entry=shortStamp(stored),prefix=entry.isEmpty()?"":"入柜 "+entry+" · ";if(stale||kind.equals("unavailable")||kind.equals("estimated")&&stamp(deadline).toEpochMilli()-18*3600000L>now+120000)return prefix+"计时待同步";if(kind.equals("retained"))return prefix+"平台显示滞留";if(!kind.equals("estimated"))return prefix+"平台未标滞留 · 计时待同步";long left=stamp(deadline).toEpochMilli()-now;if(left<=0)return prefix+"参考时间已到 · 待同步";long minutes=(left+59999)/60000;String remaining=String.format(Locale.ROOT,"%02d:%02d",minutes/60,minutes%60);return prefix+(basis.equals("reset_observed_estimate")?"重置后约剩 ":"约剩 ")+remaining;}
        public String detail(long now){if(!valid())return "";String text=caption(now);if(!reset.isEmpty())text+="\n发现滞留解除 "+shortStamp(reset)+"（发现时间，非实际重置时间）";return text+"\n"+(message.isEmpty()?"按18小时参考估算，实际状态以丰巢为准。":message);}
        public long referenceDeadline(long now){if(!valid()||stale||!kind.equals("estimated"))return Long.MAX_VALUE;Instant due=stamp(deadline),seen=stamp(observed);return due!=null&&seen!=null&&due.toEpochMilli()>now&&seen.toEpochMilli()<=now+120000?due.toEpochMilli():Long.MAX_VALUE;}
    }

    public static boolean manualQueryCanContinue(int expected,int current,String binding,String currentBinding){return expected==current&&binding!=null&&!binding.isEmpty()&&binding.equals(currentBinding);}
    public static boolean preferLocalQuery(boolean previousLocal,boolean cellular,boolean wifi,boolean ethernet){return previousLocal&&!(cellular&&!wifi&&!ethernet);}
    public static String manualQueryRoute(int expected,int current,String binding,String currentBinding,boolean local,boolean remote){if(!manualQueryCanContinue(expected,current,binding,currentBinding))return "cancel";return local?"local":remote?"remote":"unavailable";}
    public static boolean progressSnapshotDue(long now,long previous,int completed,int previousCompleted){if(now<0||completed<0)return false;if(previous<=0||now<previous)return true;long elapsed=now-previous;return elapsed>=10000&&completed!=previousCompleted||elapsed>=30000;}

    public static boolean usablePickupCode(String value){return value!=null&&!value.trim().toLowerCase(Locale.ROOT).matches("|needsms|need_sms|null|none|unknown|undefined|--|暂无|无|待获取|0|-1|true|false");}

    /** Server actionability is separate from physical carrier status. */
    public static String pickupAction(String status,boolean absent,boolean manual,String code,boolean risk,boolean known,String declared,boolean receipt){
        if(known&&"review".equals(declared))return "review";
        if(!"pending".equals(status)||manual)return "none";
        if(absent)return known&&"records_only".equals(declared)?risk?"review":"records_only":"none";
        boolean hasCode=usablePickupCode(code);
        if(risk)return "review";
        if(known){
            if("ready".equals(declared)&&hasCode||"code_missing".equals(declared)&&!hasCode||"review".equals(declared)||"records_only".equals(declared))return declared;
            return "review";
        }
        return !hasCode&&receipt?"records_only":"review";
    }


    /** A successful pickup scope is independent from a partial receive scope. */
    public static boolean assistantPickupSourceReady(String accountProvider,boolean enabled,String loginKind,String accountStatus,String parentKind,String sourceProvider,String scope,boolean sourceEnabled,boolean present,String scopeStatus,String success,boolean currentScope){
        if(!"pdd".equals(accountProvider)||!"pdd".equals(sourceProvider)||!enabled||!"authenticated".equals(loginKind)||accountStatus==null||!accountStatus.matches("ready|success|partial|incomplete|pagination")||!("ready".equals(parentKind)||"partial".equals(parentKind)))return false;
        return "assistant_pickup".equals(scope)&&sourceEnabled&&present&&"ready".equals(scopeStatus)&&currentScope&&success!=null&&success.matches("20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})")&&transportInstant(success)!=null;
    }

    public static String queryCoverageText(boolean assistant){return assistant?"拼多多已启用物流助手，查询主号及已绑定号码的待取与收件；收件当前仅取首屏，非全量。京东仍查询主号购物订单，独立京东快递 App 的亲友清单尚未接入；停用账号未结束信息按缓存保留。":"京东、拼多多目前查询主号购物订单，亲友收件清单尚未接入；停用账号未结束信息按缓存保留。";}
    public static boolean observedReceivePages(String message){return receiveCoverageKind(message).equals("paged");}
    public static String receiveCoverageKind(String message){if(message==null)return "partial";java.util.regex.Matcher match=java.util.regex.Pattern.compile("^收件清单本轮([0-9]{1,3})条（(?:(首屏|分页观察)，非全量|仅首屏)）。(?:$|；)").matcher(message);if(!match.find())return "partial";try{if(Integer.parseInt(match.group(1))>300)return "partial";}catch(Exception badCount){return "partial";}return "分页观察".equals(match.group(2))?"paged":"first";}
    public static String currentReceiveCoverage(boolean enabled,String status,String attempt,String success,String message){return enabled&&"partial".equals(status)&&attempt!=null&&attempt.equals(success)&&queryInstant(success)!=null?receiveCoverageKind(message):"partial";}
    public static String queryCoverageText(boolean assistant,boolean observedPages){return assistant&&observedPages?queryCoverageText(true).replace("收件当前仅取首屏，非全量。","部分账号本轮观察到收件分页，仍非全量；其他账号范围见各自查询记录。"):queryCoverageText(assistant);}
    public static String queryCoverageText(boolean assistant,String receiveCoverage){if(!assistant)return queryCoverageText(false);if("paged".equals(receiveCoverage))return queryCoverageText(true,true);return queryCoverageText(true).replace("收件当前仅取首屏，非全量。","first".equals(receiveCoverage)?"部分账号收件仅首屏；其他账号范围见各自记录，均不代表全量。":"收件清单仅代表已取得记录，覆盖范围见各账号详情。");}
    public static boolean pickupCodeSourceMatches(String status,boolean present,boolean eligible,String expected,String actual){return "pending".equals(status)&&present&&eligible&&expected!=null&&!expected.trim().isEmpty()&&actual!=null&&expected.trim().equals(actual.trim());}
    public static String verifiedPickupScopeSummary(boolean receivePartial,boolean otherPartial){return "当前取件码已核对"+(otherPartial?" · 其他查询范围未查全":receivePartial?" · 其他收件清单仅首屏":"");}
    public static String verifiedPickupScopeSummary(boolean receivePartial,boolean otherPartial,boolean paged){return receivePartial&&paged&&!otherPartial?"当前取件码已核对 · 其他收件清单分页观察，非全量":verifiedPickupScopeSummary(receivePartial,otherPartial);}
    public static String verifiedPickupScopeSummary(boolean receivePartial,boolean otherPartial,String receiveCoverage){if(receivePartial&&!otherPartial&&"partial".equals(receiveCoverage))return "当前取件码已核对 · 其他收件范围未查全";return verifiedPickupScopeSummary(receivePartial,otherPartial,"paged".equals(receiveCoverage));}

    /** Family overview alerts are genuine query failures, not ordinary partial coverage. */
    public static boolean familyQueryFailureKind(String kind){return kind!=null&&kind.matches("invalid_response|upstream|network|rate_limit|unknown");}
    public static String familyQueryFailureLabel(String provider,String kind,int count){
        if(count<=0)return "";if(count>1)return count+" 个账号查询异常";
        if("invalid_response".equals(kind)||"upstream".equals(kind))return ("jd".equals(provider)||"pdd".equals(provider)?"订单":"包裹")+"查询失败";
        if("network".equals(kind))return "网络连接失败";if("rate_limit".equals(kind))return "查询受限";return "查询状态未确认";
    }

    public static String maskPhone(String value) {
        if (value == null) return "";
        String number = value.trim();
        if (number.matches("1[0-9]{10}")) return number.substring(0, 3) + "••••" + number.substring(7);
        // Never invent a full phone number from suffixes or platform privacy numbers.
        return number;
    }

    public static boolean validPhone(String value) {
        return value != null && value.matches("1[0-9]{10}");
    }

    public static String displayPhone(String full, String masked, boolean reveal) {
        if (validPhone(full)) return reveal ? full : maskPhone(full);
        return masked == null || masked.isEmpty() ? "号码待核对" : maskPhone(masked);
    }

    public static String statusLabel(String status) {
        if ("pending".equals(status)) return "等待本人领取";
        if ("in_transit".equals(status)) return "运输途中";
        if ("collected".equals(status)) return "已取 / 已签收";
        if ("exception".equals(status)) return "物流异常";
        return "状态待核对";
    }
    public static String statusLabel(String status,boolean manualCollected){return manualCollected?"本人确认已取":statusLabel(status);}
    /** Presentation-only timestamp evidence for parcels already completed by NAS. */
    public static boolean completionNode(String text,String stage,String origin,String scope,boolean withdrawalOnly){
        String value=text==null?"":text;if(value.isEmpty()||"unmatched_lifecycle".equals(scope)||"courier_collection".equals(scope))return false;
        if(value.matches("(?s).*(?:拒收|退回|丢失|破损|配送异常|运输异常|配送失败|签收失败|派送失败|投递失败|未成功).*")||java.util.regex.Pattern.compile("(?:未|尚未|没有|未能|无法|不能|非|预计|预估|计划|待|等待|准备|即将|将于).{0,18}(?:签收|妥投|取件|领取|取出|取走|送达|配送完成|完成配送|派送成功|投递)|配送(?:尚未|未|没有|无法|不能).{0,6}完成").matcher(value).find())return false;
        if(java.util.regex.Pattern.compile("(?:本人|收件人|客户|您|你)已从[^，。；;]{0,24}取[出走]").matcher(value).find())return true;
        if(java.util.regex.Pattern.compile("(?:快递员|揽收员|寄件员|揽件员|派件员|配送员|上门|寄件).{0,8}(?:已)?(?:取件|取走|取出|领取)").matcher(value).find())return false;
        boolean withdrawal=java.util.regex.Pattern.compile("(?:本人|收件人|客户)已取件|已领取|已取出|已取走|(?:本人|收件人|客户|您|你)已从[^，。；;]{0,24}取[出走]|已.{0,12}取[出走].{0,5}签收").matcher(value).find();
        if(withdrawal&&(!"courier_collection".equals(scope)||java.util.regex.Pattern.compile("本人|收件人|客户|您|你|已取走|已领取").matcher(value).find()))return true;
        if(withdrawalOnly)return false;
        if("source".equals(origin)&&stage!=null&&stage.matches("待取件|待领取|待自提|等待取件|等待领取|已入柜|暂存"))return false;
        if(java.util.regex.Pattern.compile("(?:已送达|已投递|已送至|已到达).{0,60}(?:代收点|驿站|自提点|服务站|快递柜|自提柜|柜机|丰巢)|已入库").matcher(value).find()&&!java.util.regex.Pattern.compile("已签收|签收成功|已妥投").matcher(value).find())return false;
        if(java.util.regex.Pattern.compile("代收(?!点)|代签|代理.{0,8}签收|(?:签收人[:：\\s]*|由)[^，。；;]{0,12}(?:门卫|保安|前台)|签收人[:：\\s]*[^，。；;]{0,12}代收点|待取件|待自提|等待领取|等待取件|请取件|请领取|请自提|请自取|等待自提|待自取|(?:请|等待|待).{0,12}(?:取件(?!码)|领取|自提|自取)|已入柜|暂存|已存放|(?:放入|放在|存放在|入库).{0,80}(?:代收点|驿站|服务站|自提点|快递柜|自提柜|柜机|丰巢)").matcher(value).find())return false;
        if(java.util.regex.Pattern.compile("(?:(?:已|已经)送达|(?:已|已经)?到达|投递至)(?:(?!收件人|本人|客户|您|你)[^，。；;]){0,60}(?:配送站|配送中心|分拣中心|分拨中心|转运中心|网点|营业部|物流中心|处理中心|营业点|营业站|快递营业厅)|(?:已|正|正在)离开|发往|运往|运输中|正在运输|正在转运|派送中|配送中|派件中|继续派送|已揽收|已发货|准备签收").matcher(value).find())return false;
        if(java.util.regex.Pattern.compile("(?:收件人|您|客户|请)[^，。；;]{0,8}凭(?:取件码|提货码)[^，。；;]{0,50}(?:领取|取件(?!码))").matcher(value).find()&&!java.util.regex.Pattern.compile("已签收|签收成功|已领取|已取走").matcher(value).find())return false;
        boolean physical=java.util.regex.Pattern.compile("已签收|签收成功|已由[^，。；;]{1,48}签收|(?:已|已经)妥投|(?:已|已经)送达|配送(?:已)?完成|(?:已|已经)完成配送|(?:已)?派送成功|已投递|(?:已)?派送至(?:本人|收件人|客户)").matcher(value).find();
        if(physical)return true;
        if(java.util.regex.Pattern.compile("订单(?:已)?完成|交易成功|确认收货|已收货|订单已提交|支付成功|商家备货").matcher(value).find())return false;
        return !"courier_collection".equals(scope)&&"source".equals(origin)&&stage!=null&&stage.matches("已签收|签收成功|快件签收|已妥投|妥投|已送达|配送完成|配送已完成|已完成配送|派送成功|已派送成功|已投递|已领取|DELIVERED");
    }
    public static String completionDay(Instant point){return point==null?"":point.atZone(ZoneId.of("Asia/Shanghai")).toLocalDate().toString();}
    public static String completionGroup(String day,Instant now){
        if(day==null||day.isEmpty())return "日期待确认";
        try{java.time.LocalDate date=java.time.LocalDate.parse(day),today=now.atZone(ZoneId.of("Asia/Shanghai")).toLocalDate();String shortDate=java.time.format.DateTimeFormatter.ofPattern("MM月dd日").format(date);return date.equals(today)?"今天 · "+shortDate:date.equals(today.minusDays(1))?"昨天 · "+shortDate:date.toString();}catch(Exception unknown){return "日期待确认";}
    }

    public static String typeOfLocation(String provider, String location) {
        String text = location == null ? "" : location;
        if (text.contains("丰巢") || text.contains("快递柜") || text.contains("智能柜") || text.contains("自提柜")) return "locker";
        if (text.contains("驿站") || text.contains("代收") || text.contains("门店") || text.contains("服务站") || text.contains("妈妈站")) return "station";
        if (text.isEmpty() && "fengchao".equals(provider)) return "locker";
        return "other";
    }

    public static int compareCodes(String first, String second) {
        String a = first == null ? "" : first.trim();
        String b = second == null ? "" : second.trim();
        if (a.isEmpty() != b.isEmpty()) return a.isEmpty() ? 1 : -1;
        String[] aa = a.split("[-—\\s]+"), bb = b.split("[-—\\s]+");
        for (int i = 0; i < Math.min(aa.length, bb.length); i++) {
            int compare;
            if (aa[i].matches("[0-9]+") && bb[i].matches("[0-9]+")) {
                String an = aa[i].replaceFirst("^0+(?!$)", "");
                String bn = bb[i].replaceFirst("^0+(?!$)", "");
                compare = Integer.compare(an.length(), bn.length());
                if (compare == 0) compare = an.compareTo(bn);
            } else compare = aa[i].compareToIgnoreCase(bb[i]);
            if (compare != 0) return compare;
        }
        return Integer.compare(aa.length, bb.length);
    }

    public static String safeEndpoint(String value) {
        try {
            URI uri = new URI(value == null ? "" : value.trim());
            if (uri.getUserInfo() != null || uri.getFragment() != null || uri.getHost() == null) return "";
            String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
            if (scheme.equals("https")) return uri.toASCIIString();
            if (!scheme.equals("http") || !isPrivateHost(uri.getHost())) return "";
            return uri.toASCIIString();
        } catch (Exception ignored) { return ""; }
    }

    public static boolean isPrivateHost(String host) {
        if (host == null) return false;
        String h = host.toLowerCase(Locale.ROOT);
        if (h.equals("localhost") || h.equals("127.0.0.1") || h.equals("[::1]") || h.equals("::1")) return true;
        String[] octets = h.split("\\.");
        if (octets.length != 4) return false;
        int[] v = new int[4];
        for (int i = 0; i < 4; i++) {
            try { v[i] = Integer.parseInt(octets[i]); } catch (Exception ex) { return false; }
            if (v[i] < 0 || v[i] > 255 || !octets[i].matches("[0-9]{1,3}")) return false;
        }
        return v[0] == 10 || (v[0] == 192 && v[1] == 168) || (v[0] == 172 && v[1] >= 16 && v[1] <= 31);
    }

    public static String safeError(String code) {
        if ("auth".equals(code)) return "连接授权需要更新，已保留上次包裹";
        if ("invalid".equals(code)) return "返回内容暂不完整，已保留上次包裹";
        if ("unconfigured".equals(code)) return "尚未设置查询入口";
        return "暂时连不上家里的快递服务，已保留上次包裹";
    }
    public static boolean historicalPending(String status,String updated,Instant now){
        if(!"pending".equals(status)||updated==null||updated.isEmpty())return false;Instant point;
        try{point=Instant.parse(updated);}catch(Exception first){try{point=OffsetDateTime.parse(updated).toInstant();}catch(Exception second){try{point=LocalDateTime.parse(updated.replace(' ','T')).atZone(ZoneId.of("Asia/Shanghai")).toInstant();}catch(Exception last){return false;}}}
        return point.isBefore(now.minusSeconds(30L*86400));
    }
    /** Only explicit platform trace dates; no snapshot/query time or relative-time guessing. */
    public static Instant transportInstant(String value){
        String raw=value==null?"":value.trim();Instant point;
        try{
            if(raw.matches("[0-9]{10}|[0-9]{13}"))point=raw.length()==13?Instant.ofEpochMilli(Long.parseLong(raw)):Instant.ofEpochSecond(Long.parseLong(raw));
            else{
                if(!raw.matches("[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\\.[0-9]+)?)?(?:Z|[+-][0-9]{2}:?[0-9]{2})?"))return null;
                String normalized=raw.replace(' ','T').replaceFirst("([+-][0-9]{2})([0-9]{2})$","$1:$2");
                if(normalized.endsWith("Z")||normalized.matches(".*[+-][0-9]{2}:[0-9]{2}$"))point=OffsetDateTime.parse(normalized).toInstant();
                else point=LocalDateTime.parse(normalized).atZone(ZoneId.of("Asia/Shanghai")).toInstant();
            }
            int year=point.atZone(ZoneId.of("UTC")).getYear();return year>=2000&&year<=2100?point:null;
        }catch(Exception ignored){return null;}
    }
    public static boolean historicalEvents(String status,List<String> dates,Instant now){
        if(!"pending".equals(status)||dates==null||dates.isEmpty()||now==null)return false;Instant newest=null;
        for(String value:dates){Instant point=transportInstant(value);if(point==null)return false;if(newest==null||point.isAfter(newest))newest=point;}
        return newest!=null&&newest.isBefore(now.minusSeconds(30L*86400));
    }
    public static String locationKey(String group,String location){return group!=null&&!group.isEmpty()?group:location==null||location.isEmpty()?"取件地点待补充":location;}
    public static String pickupSort(String value){return "phone".equals(value)||"code".equals(value)||"deadline".equals(value)?value:"default";}

    /** A display section never changes carrier status or proves that a parcel was taken. */
    public static String logisticsDisplayKind(String status,boolean declared,String kind,boolean suspended){
        if(!"in_transit".equals(status))return "none";
        if(declared&&kind!=null&&kind.matches("current|history|order"))return kind;
        return suspended?"history":"current";
    }
    public static boolean logisticsContextMatches(String selectedPlace,String place,String selectedPhone,List<String> phones){
        return (selectedPlace==null||selectedPlace.isEmpty()||selectedPlace.equals(place))&&(selectedPhone==null||selectedPhone.isEmpty()||phones!=null&&phones.contains(selectedPhone));
    }
    public static String querySummaryKind(String login,String health){
        if("expired".equals(login))return "auth";if("verification".equals(login))return "verification";if("unconnected".equals(login))return "unconnected";
        if(!"authenticated".equals(login))return "unknown";
        return health!=null&&health.matches("ready|partial|auth|verification|rate_limit|network|upstream|invalid_response|waiting|syncing|unconnected|unknown")?health:"unknown";
    }
    public static String querySummaryLabel(String kind){
        if(kind==null)return "状态待确认";
        switch(kind){case "partial":return "覆盖受限";case "auth":return "登录失效";case "verification":return "需验证";case "rate_limit":return "查询受限";case "network":return "网络失败";case "upstream":return "查询失败";case "invalid_response":return "接口解析失败";case "waiting":return "待查询";case "syncing":return "查询中";case "unconnected":return "未登录";case "ready":return "正常";default:return "状态待确认";}
    }
    public static final class QuerySummary {
        final List<String> times=new ArrayList<>();
        final java.util.Map<String,Integer> kinds=new java.util.LinkedHashMap<>();
        int activeCount;boolean failed;
        public void add(boolean enabled,String success,String login,String health){if(!enabled)return;activeCount++;if(queryInstant(success)!=null)times.add(success);String kind=querySummaryKind(login,health);kinds.put(kind,kinds.getOrDefault(kind,0)+1);if(kind.matches("auth|verification|rate_limit|network|upstream|invalid_response|unknown"))failed=true;}
        public String caption(){String result=queryTimeRange(times);for(java.util.Map.Entry<String,Integer> kind:kinds.entrySet())if(!kind.getKey().equals("ready"))result+=" · "+kind.getValue()+" "+querySummaryLabel(kind.getKey());return result;}
    }
    public static Instant queryInstant(String raw){if(raw==null||raw.trim().isEmpty())return null;try{return Instant.parse(raw);}catch(Exception first){try{return OffsetDateTime.parse(raw).toInstant();}catch(Exception second){return null;}}}
    public static String queryTimeRange(List<String> values){
        Instant oldest=null,newest=null;for(String raw:values){Instant point=queryInstant(raw);if(point==null)continue;if(oldest==null||point.isBefore(oldest))oldest=point;if(newest==null||point.isAfter(newest))newest=point;}
        if(oldest==null)return "尚未成功查询";
        java.time.format.DateTimeFormatter full=java.time.format.DateTimeFormatter.ofPattern("MM-dd HH:mm:ss").withZone(ZoneId.of("Asia/Shanghai"));
        if(oldest.equals(newest))return full.format(oldest);
        java.time.format.DateTimeFormatter clock=java.time.format.DateTimeFormatter.ofPattern("HH:mm:ss").withZone(ZoneId.of("Asia/Shanghai"));
        boolean sameDay=oldest.atZone(ZoneId.of("Asia/Shanghai")).toLocalDate().equals(newest.atZone(ZoneId.of("Asia/Shanghai")).toLocalDate());
        return full.format(oldest)+" — "+(sameDay?clock.format(newest):full.format(newest));
    }
    public static String providerLabel(String provider){if("fengchao".equals(provider))return "丰巢";if("cainiao".equals(provider))return "菜鸟";if("jd".equals(provider))return "京东";if("pdd".equals(provider)||"pinduoduo".equals(provider))return "拼多多";return provider==null?"平台":provider;}
    public static boolean queryIssue(String status){return status!=null&&!status.isEmpty()&&!status.equals("ready")&&!status.equals("success")&&!status.equals("syncing")&&!status.equals("connected")&&!status.equals("not_connected");}
    public static int pollSeconds(boolean activeQuery,boolean local){return activeQuery&&local?3:local?30:90;}
    public static boolean snapshotConfirms(String expected,String actual,String state){return expected!=null&&!expected.isEmpty()&&expected.equals(actual)&&("completed".equals(state)||"failed".equals(state));}
    public static long snapshotRetryMillis(int attempts,boolean local){long base=local?2000L:5000L;return Math.min(20000L,base*(1L<<Math.max(0,Math.min(4,attempts-1))));}
    public static boolean snapshotRegresses(String previousTime,String nextTime,String previousId,String previousState,String nextId,String nextState){
        Instant previous=queryInstant(previousTime),next=queryInstant(nextTime);if(previous!=null&&next!=null&&next.isBefore(previous))return true;
        return previousId!=null&&!previousId.isEmpty()&&previousId.equals(nextId)&&("completed".equals(previousState)||"failed".equals(previousState))&&("queued".equals(nextState)||"running".equals(nextState));
    }
}
