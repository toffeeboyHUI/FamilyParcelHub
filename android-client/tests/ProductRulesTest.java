package com.familyparcel.app;

import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.Map;
import java.time.Instant;

/** Synthetic behavior checks. No Android, network, account or storage access. */
public final class ProductRulesTest {
    static int checks;
    static void check(boolean value,String label){checks++;if(!value)throw new AssertionError(label);}
    static Map<String,RefreshChanges.Entry> entries(boolean firstPickup,boolean firstTaken,String firstEvent){Map<String,RefreshChanges.Entry> result=new LinkedHashMap<>();result.put("synthetic-a",new RefreshChanges.Entry(firstPickup,firstTaken,firstEvent));result.put("synthetic-b",new RefreshChanges.Entry(false,false,"unchanged"));return result;}
    public static void main(String[] args){
        for(String status:new String[]{"pending","collected","unknown","exception",""})for(String declared:new String[]{"current","history","order","none","bad"})check(FeedLogic.logisticsDisplayKind(status,true,declared,true).equals("none"),"display field never overrides non-transit status");
        check(FeedLogic.logisticsDisplayKind("in_transit",false,"order",false).equals("current"),"unverified legacy field cannot invent order");
        check(FeedLogic.logisticsDisplayKind("in_transit",false,"",true).equals("history"),"explicit source pause retains legacy history");
        for(String kind:new String[]{"current","history","order"})check(FeedLogic.logisticsDisplayKind("in_transit",true,kind,false).equals(kind),"valid server display decision retained: "+kind);
        for(String kind:new String[]{"none","bad",""})check(FeedLogic.logisticsDisplayKind("in_transit",true,kind,false).equals("current"),"invalid projection conservatively current");
        check(FeedLogic.logisticsContextMatches("station-a","station-a","phone-a",Arrays.asList("phone-a")),"both filters match");
        check(!FeedLogic.logisticsContextMatches("station-a","station-b","phone-a",Arrays.asList("phone-a")),"different store excluded");
        check(!FeedLogic.logisticsContextMatches("station-a","station-a","phone-b",Arrays.asList("phone-a")),"different recipient excluded");
        check(!FeedLogic.logisticsContextMatches("","station-a","phone-b",Arrays.asList("phone-a")),"phone filter works independently");
        check(FeedLogic.logisticsContextMatches("","station-a","",Arrays.asList()),"cleared context restores full list");
        check(!FeedLogic.logisticsContextMatches("","station-a","phone-b",Arrays.asList()),"privacy or unknown recipient not guessed");
        FeedLogic.QuerySummary summary=new FeedLogic.QuerySummary();summary.add(false,"2020-01-01T00:00:00Z","expired","auth");summary.add(false,"","unconnected","unconnected");summary.add(true,"2026-10-28T10:30:00Z","authenticated","partial");summary.add(true,"2026-10-28T10:35:00Z","authenticated","ready");
        check(summary.activeCount==2&&summary.times.size()==2,"paused credentials/history excluded from count and query clocks");
        check(!summary.failed&&!summary.caption().contains("失效")&&!summary.caption().contains("2020"),"paused error cannot contaminate current summary");
        check(summary.caption().contains("1 覆盖受限")&&!summary.caption().contains("异常"),"partial coverage remains distinct from login failure");
        summary.add(true,"2026-10-28T10:36:00Z","expired","ready");check(summary.failed&&summary.caption().contains("1 登录失效"),"explicit auth failure wins stale ready metadata");
        for(String kind:new String[]{"network","rate_limit","upstream","invalid_response"})check(!FeedLogic.querySummaryLabel(kind).contains("登录"),"query failures do not imply account expired: "+kind);
        check(FeedLogic.querySummaryKind("verification","ready").equals("verification"),"verification cannot be mistaken for ready");
        check(FeedLogic.querySummaryKind("unconfirmed","ready").equals("unknown"),"missing authentication evidence cannot masquerade as ready");
        check(FeedLogic.observedReceivePages("收件清单本轮31条（分页观察，非全量）。"),"only controlled page observation message selects paged wording");
        for(String message:new String[]{"收件首屏10条，非全量。","分页完成","收件清单本轮31条（分页观察，全量）。","prefix收件清单本轮31条（分页观察，非全量）。"})check(!FeedLogic.observedReceivePages(message),"unknown text cannot claim page observation");
        check(FeedLogic.queryCoverageText(true,true).contains("仍非全量")&&!FeedLogic.queryCoverageText(true,true).contains("仅取首屏"),"verified paging describes bounded observation, never full family coverage");
        check(FeedLogic.verifiedPickupScopeSummary(true,false,true).contains("分页观察，非全量"),"verified code note respects current receive observation");
        check(FeedLogic.receiveCoverageKind("收件清单本轮10条（仅首屏）。").equals("first"),"explicit old first-page message remains compatible");
        check(FeedLogic.receiveCoverageKind("收件清单本轮10条（首屏，非全量）。").equals("first"),"actual published first-page controlled message remains compatible");
        check(FeedLogic.receiveCoverageKind("收件清单本轮300条（分页观察，非全量）。；保留旧记录").equals("paged"),"bounded page prefix may retain separate warning suffix");
        check(FeedLogic.receiveCoverageKind("收件清单本轮301条（分页观察，非全量）。").equals("partial"),"impossible observation count cannot claim known paging");
        String scopedAt="2026-10-28T10:00:00Z",pagedMessage="收件清单本轮31条（分页观察，非全量）。";
        check(FeedLogic.currentReceiveCoverage(true,"partial",scopedAt,scopedAt,pagedMessage).equals("paged"),"same-round successful partial scope describes observed pages");
        check(FeedLogic.currentReceiveCoverage(true,"partial","2026-10-28T10:01:00Z",scopedAt,pagedMessage).equals("partial"),"later failed attempt cannot reuse old paging success");
        for(String status:new String[]{"upstream_error","network_error","syncing","ready","paused"})check(FeedLogic.currentReceiveCoverage(true,status,scopedAt,scopedAt,pagedMessage).equals("partial"),"unexpected source status cannot claim this page observation: "+status);
        check(FeedLogic.currentReceiveCoverage(false,"partial",scopedAt,scopedAt,pagedMessage).equals("partial"),"paused scope cannot claim active observed pages");
        check(FeedLogic.receiveCoverageKind("未知分页状态").equals("partial"),"unknown scope message never guesses first-page or paged success");
        check(!FeedLogic.queryCoverageText(true,"partial").contains("仅首屏")&&!FeedLogic.queryCoverageText(true,"partial").contains("观察到"),"unverified global scope is described generically");
        check(FeedLogic.verifiedPickupScopeSummary(true,false,"partial").contains("未查全"),"unverified linked receive scope does not guess first page");
        String stored="2026-10-28T00:00:00Z",due="2026-10-28T18:00:00Z",seen="2026-10-28T01:00:00Z";long now=Instant.parse("2026-10-28T12:00:00Z").toEpochMilli();
        FeedLogic.LockerTiming timing=new FeedLogic.LockerTiming("estimated","stored_at_estimate",stored,due,"",seen,false,"");check(timing.referenceDeadline(now)==Instant.parse(due).toEpochMilli(),"only reliable live estimate participates in due sorting");
        check(timing.referenceDeadline(Instant.parse(due).toEpochMilli())==Long.MAX_VALUE,"expired estimate is not declared retained");
        check(timing.referenceDeadline(Instant.parse("2026-10-27T23:00:00Z").toEpochMilli())==Long.MAX_VALUE,"future observed clock excluded from urgency");
        for(String kind:new String[]{"retained","awaiting_platform","unavailable"}){String basis=kind.equals("retained")?"platform_retained":kind.equals("unavailable")?"stale":"awaiting_platform";check(new FeedLogic.LockerTiming(kind,basis,stored,"","",seen,kind.equals("unavailable"),"").referenceDeadline(now)==Long.MAX_VALUE,"nonnumeric platform state has no guessed due time");}
        check(FeedLogic.pickupSort("deadline").equals("deadline")&&FeedLogic.pickupSort("unknown").equals("default"),"new sorting preference is explicit and legacy safe");
        RefreshChanges changes=new RefreshChanges();Map<String,RefreshChanges.Entry> before=entries(true,false,"event-1");String t0="2026-10-28T10:00:00Z",t1="2026-10-28T10:01:00Z";
        changes.begin(1,"household-a",t0,before);changes.observe(1,"household-a","unrelated","completed",t1,entries(false,true,"event-2"));check(changes.notice().isEmpty(),"unbound or unrelated snapshot cannot report changes");
        changes.bind("task-a");changes.observe(1,"household-a","task-a","running",t1,before);check(changes.notice().equals("已返回记录暂未变化"),"generated_at or account clocks alone do not change parcels");
        Map<String,RefreshChanges.Entry> after=entries(false,true,"event-2");after.put("synthetic-new",new RefreshChanges.Entry(true,false,"new-ready"));changes.observe(1,"household-a","task-a","running",t1,after);check(changes.notice().contains("新增待取 1")&&changes.notice().contains("已取 1")&&changes.notice().contains("物流变化 0"),"real business transitions counted without double count");
        changes.observe(1,"household-a","task-a","completed","2026-10-28T09:00:00Z",before);check(changes.notice().startsWith("已返回变化"),"regressive feed cannot erase progress");
        changes.observe(1,"household-a","task-a","completed",t1,after);check(changes.notice().startsWith("本次清单变化")&&!changes.active(),"matching terminal marks final summary");
        changes.observe(1,"household-a","task-a","running","2026-10-28T10:02:00Z",before);check(changes.notice().contains("已取 1"),"terminal task cannot revert to running");
        changes.observe(1,"household-a","task-a","completed","2026-10-28T10:03:00Z",before);check(changes.notice().contains("已取 1"),"later scheduled snapshot cannot amend completed manual statistics using old retained receipt");
        changes.observe(1,"household-a","task-b","running","2026-10-28T10:02:00Z",before);check(changes.notice().isEmpty(),"later unrelated task clears outdated manual notice");
        changes.begin(1,"household-a",t0,before);changes.bind("task-a");changes.observe(2,"household-a","task-a","completed",t1,after);check(changes.notice().isEmpty()&&!changes.active(),"connection generation change cancels difference");
        changes.begin(1,"household-a",t0,before);changes.bind("task-a");changes.observe(1,"household-b","task-a","completed",t1,after);check(changes.notice().isEmpty(),"another family binding never compares");
        changes.begin(1,"household-a",t0,null);changes.bind("task-a");changes.observe(1,"household-a","task-a","completed",t1,after);check(changes.notice().isEmpty(),"first load has no baseline and no invented new parcels");
        changes.begin(1,"household-a","invalid",before);check(!changes.active(),"invalid baseline date not comparable");
        changes.begin(1,"household-a",t0,before);changes.bind("task-a");changes.observe(1,"household-a","task-a","completed","invalid",after);check(changes.notice().isEmpty(),"invalid new timestamp cannot invent fresh update");
        changes.observe(1,"household-a","task-a","completed",t1,new LinkedHashMap<>());check(changes.notice().equals("本次未发现包裹变化"),"missing record does not prove taken");
        changes.begin(1,"household-a",t0,before);changes.bind("task-a");Map<String,RefreshChanges.Entry> manual=entries(false,false,"manual-text");manual.put("synthetic-a",new RefreshChanges.Entry(false,false,true,"manual-text"));manual.put("old-discovered",new RefreshChanges.Entry(false,true,"old-terminal"));changes.observe(1,"household-a","task-a","failed",t1,manual);check(changes.notice().contains("部分查询未完成")&&!changes.notice().contains("物流变化"),"manual confirmation and discovered old terminal not claimed as any platform change");
        for(RefreshChanges.Entry restored:new RefreshChanges.Entry[]{new RefreshChanges.Entry(true,false,false,"restored-pending"),new RefreshChanges.Entry(false,true,false,"platform-collected")}){changes.begin(1,"household-a",t0,manual);changes.bind("task-a");Map<String,RefreshChanges.Entry> restoredMap=new LinkedHashMap<>(manual);restoredMap.put("synthetic-a",restored);changes.observe(1,"household-a","task-a","completed",t1,restoredMap);check(changes.notice().equals("本次未发现包裹变化"),"before manual confirmation blocks withdrawal or later platform-terminal attribution");}
        changes.begin(1,"household-a",t0,before);changes.bind("task-a");Map<String,RefreshChanges.Entry> newlyManual=new LinkedHashMap<>(before);newlyManual.put("new-manual",new RefreshChanges.Entry(true,false,true,"new-manual"));changes.observe(1,"household-a","task-a","completed",t1,newlyManual);check(changes.notice().equals("本次未发现包裹变化"),"new manual entry is not an arrival");
        changes.begin(1,"household-a",t0,before);changes.bind("task-a",true);changes.observe(1,"household-a","task-a","completed",t1,after);check(changes.notice().startsWith("合并查询后清单变化")&&!changes.notice().contains("本轮"),"joining an earlier task describes only observed changes after attachment");
        check(before.get("synthetic-a").pickup&&!before.get("synthetic-a").collected,"source baseline remains immutable");
        System.out.println("PASS "+checks+" product classification, query health, filters, timing and bound refresh change checks");
    }
}
