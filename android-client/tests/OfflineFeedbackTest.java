package com.familyparcel.app;

import java.util.Arrays;
import java.util.ArrayList;
import java.util.List;

/** Synthetic failure and merged-source cases only; no Android, NAS or real records. */
public final class OfflineFeedbackTest {
    static int checks;
    static void check(boolean value,String why){checks++;if(!value)throw new AssertionError(why);}
    static PickupSourceGroups.Entry entry(String code,String label,String account,String place,String stamp,boolean eligible){return new PickupSourceGroups.Entry(code,label,account,place,stamp,stamp,"pending",eligible);}
    public static void main(String[] ignored)throws Exception{
        for(String code:new String[]{"auth","invalid","unconfigured","network","service","security","tls","setup_wifi","snapshot_older","cache","request"}){
            check(ReadFeedback.errorCode(new Exception(code)).equals(code),"controlled error preserved: "+code);
            check(!ReadFeedback.caption(code,true,"10-29 08:30").contains("离线"),"generic read failure never asserts offline: "+code);
            check(ReadFeedback.caption(code,true,"10-29 08:30").contains("10-29 08:30"),"retained snapshot time visible: "+code);
            check(ReadFeedback.caption(code,false,"").endsWith("查看连接"),"no invented cache without feed: "+code);
            check(!ReadFeedback.reason(code).isEmpty(),"actionable fixed reason: "+code);
        }
        for(int status:new int[]{300,301,404,408,409,429,500,502,503})check(ReadFeedback.httpFailure(status).equals("service"),"HTTP response is not a socket disconnect: "+status);
        for(int status:new int[]{401,403})check(ReadFeedback.httpFailure(status).equals("auth"),"HTTP auth is connection auth, not platform state");
        for(Exception error:new Exception[]{new java.net.ConnectException(),new java.net.SocketTimeoutException(),new java.net.UnknownHostException(),new java.net.NoRouteToHostException(),new java.net.SocketException(),new java.io.InterruptedIOException()})check(ReadFeedback.errorCode(error).equals("network"),"actual connection exception classified");
        check(ReadFeedback.errorCode(new javax.net.ssl.SSLHandshakeException("synthetic")).equals("tls"),"TLS remains safe and distinct");
        check(ReadFeedback.errorCode(new SecurityException("synthetic")).equals("security"),"permission not offline");
        check(ReadFeedback.errorCode(new IllegalArgumentException("synthetic")).equals("invalid"),"argument/content not offline");
        check(ReadFeedback.errorCode(new java.net.URISyntaxException("synthetic","synthetic")).equals("invalid"),"address not offline");
        check(ReadFeedback.errorCode(new java.io.IOException("synthetic")).equals("request"),"unknown IO not assumed offline");
        check(ReadFeedback.errorCode(new NullPointerException("synthetic")).equals("request"),"programming failure not offline");
        check(ReadFeedback.errorCode(new Exception("invalid_route_host_2")).equals("invalid"),"rejected route has format category");
        check(ReadFeedback.errorCode(new Exception("synthetic-token-never-echo")).equals("request"),"unknown raw error discarded");
        check(!ReadFeedback.reason("synthetic-token-never-echo").contains("synthetic-token"),"raw error never reaches UI");
        for(String specific:new String[]{"auth","invalid","service","security","tls"}){
            check(ReadFeedback.preferFailure(specific,"network").equals(specific),"fallback timeout cannot erase meaningful response: "+specific);
            check(ReadFeedback.preferFailure("network",specific).equals(specific),"meaningful remote response wins: "+specific);
        }
        check(ReadFeedback.connectionFailure("network")&&ReadFeedback.connectionFailure("tls"),"only connection errors are connection category");
        for(String code:new String[]{"auth","invalid","service","snapshot_older","cache","request"})check(!ReadFeedback.connectionFailure(code),"non-network error distinct: "+code);
        String safe=ReadFeedback.safeAddress("https://share.example.test:8443/s/SYNTHETIC-CAPABILITY?token=SYNTHETIC-TOKEN");
        check(safe.equals("https://share.example.test:8443"),"only safe origin appears in settings");
        check(!safe.contains("CAPABILITY")&&!safe.contains("TOKEN"),"share path and query omitted");
        check(ReadFeedback.safeAddress("file:///synthetic/private").equals("未设置"),"non-network settings rejected");
        check(ReadFeedback.safeAddress("bad").equals("未设置"),"invalid settings don't invent endpoint");
        List<PickupSourceGroups.Entry> rows=Arrays.asList(entry("12345678","柜来源","a","柜原名","2026-10-29T01:00:00Z",true),entry("12345678","亲友来源","b","驿站原名","2026-10-29T01:01:00Z",true),entry("12345678","另一范围","b","另一原名","2026-10-29T01:02:00Z",false));
        List<PickupSourceGroups.Group> groups=PickupSourceGroups.withinParcel(rows);
        check(groups.size()==1,"same merged parcel code appears in one group");check(groups.get(0).sources.size()==3,"all source rows remain auditable");
        for(int i=0;i<rows.size();i++){
            PickupSourceGroups.Entry actual=groups.get(0).sources.get(i), expected=rows.get(i);
            check(actual.accountId.equals(expected.accountId),"account provenance retained");check(actual.location.equals(expected.location),"original location retained");check(actual.eventAt.equals(expected.eventAt),"event time retained");check(actual.seenAt.equals(expected.seenAt),"query time retained");check(actual.eligible==expected.eligible,"eligibility retained, not inferred from common code");
        }
        check(rows.size()==3&&rows.get(0).code.equals("12345678"),"source input never mutated");
        List<PickupSourceGroups.Entry> distinct=new ArrayList<>(rows);distinct.add(entry("4-2-1234","另一号码","c","另一站","",false));
        check(PickupSourceGroups.withinParcel(distinct).size()==2,"different codes remain separate for conflict review");
        List<PickupSourceGroups.Group> anotherParcel=PickupSourceGroups.withinParcel(Arrays.asList(entry("12345678","另一包裹","z","其他站","",true)));
        check(anotherParcel.size()==1&&anotherParcel.get(0)!=groups.get(0)&&anotherParcel.get(0).sources.size()==1,"no cross-parcel identity or global dedup by code");
        check(PickupSourceGroups.withinParcel(Arrays.asList(entry("","空码","q","","",false),null)).isEmpty(),"blank codes don't become visible code groups");
        PickupSourceGroups.Entry fallback=new PickupSourceGroups.Entry("12345678","上次来源","a","原站","旧物流","本轮查询","pending",false,"upstream",true,true,false,false);
        check(PickupSourceGroups.evidenceCaption(fallback).equals("上次有效码 · 当前查询异常"),"fallback is neither current verified nor invented history");
        check(PickupSourceGroups.healthCaption(fallback.health).equals("平台响应异常"),"source health remains distinct from NAS reachability");
        PickupSourceGroups.Entry absent=new PickupSourceGroups.Entry("12345678","缺席来源","a","原站","旧物流","本轮查询","pending",true,"ready",true,true,true,false);
        check(PickupSourceGroups.evidenceCaption(absent).contains("本轮未列出")&&PickupSourceGroups.evidenceCaption(absent).contains("不据此判定已取"),"source absence doesn't become physical collection");
        PickupSourceGroups.Entry paused=new PickupSourceGroups.Entry("12345678","停用来源","a","原站","旧物流","本轮查询","pending",true,"ready",true,true,false,true);
        check(PickupSourceGroups.evidenceCaption(paused).contains("已停用"),"suspended source cannot claim current code even if eligible flag supplied");
        PickupSourceGroups.Entry unverified=entry("12345678","未知来源","a","原站","",false);
        check(!PickupSourceGroups.evidenceCaption(unverified).contains("历史"),"eligible false alone never invents history");
        List<PickupSourceGroups.Group> evidence=PickupSourceGroups.withinParcel(Arrays.asList(fallback,absent,paused));
        check(evidence.size()==1&&evidence.get(0).sources.get(0).fallbackEligible&&evidence.get(0).sources.get(1).absent&&evidence.get(0).sources.get(2).querySuspended,"same code keeps each raw source control flag");
        check(PickupSourceGroups.withinParcel(Arrays.asList(entry("Ab12","甲","a","","",true),entry("ab12","乙","b","","",true))).size()==2,"case distinct unknown-platform codes never normalized together");
        String[][] realHealth={{"upstream_error","平台响应异常"},{"network_error","平台连接失败"},{"auth_expired","授权需处理"},{"verification_required","需要官方验证"},{"rate_limited","平台暂时限制查询"},{"paused","来源已停用"},{"schema","平台返回格式异常"},{"terms_required","需要确认平台条款"}};
        for(String[] sample:realHealth)check(PickupSourceGroups.healthCaption(sample[0]).equals(sample[1]),"canonical source query health: "+sample[0]);
        PickupSourceGroups.Entry identified=new PickupSourceGroups.Entry("12345678","来源","account-internal","站","事件","查询","pending",false,"upstream_error",true,true,false,false,"source-internal");
        check(PickupSourceGroups.withinParcel(Arrays.asList(identified)).get(0).sources.get(0).sourceId.equals("source-internal"),"source identity retained internally without display");
        PickupSourceGroups.Entry healthPaused=new PickupSourceGroups.Entry("12345678","来源","account","站","事件","查询","pending",true,"paused",false,false,false,false);
        check(PickupSourceGroups.evidenceCaption(healthPaused).contains("已停用"),"canonical paused health cannot claim current code");
        for(boolean flag:new boolean[]{true,false}){
            PickupSourceGroups.Entry takenSource=new PickupSourceGroups.Entry("12345678","来源","a","站","事件","查询","collected",flag,"ready",flag,true,false,false);
            check(PickupSourceGroups.evidenceCaption(takenSource).contains("该来源已取")&&PickupSourceGroups.evidenceCaption(takenSource).contains("历史取件码"),"known collected source never becomes current or uncertain even with inconsistent eligibility");
        }
        PickupSourceGroups.Entry unknownSource=new PickupSourceGroups.Entry("12345678","来源","a","站","事件","查询","unknown",true,"ready",false,true,false,false);
        check(!PickupSourceGroups.evidenceCaption(unknownSource).equals("当前取件码来源"),"eligible alone cannot override unknown physical source status");
        System.out.println("PASS "+checks+" synthetic offline/source grouping checks");
    }
}
