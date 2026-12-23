package com.familyparcel.app;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Display-only grouping within ONE already merged parcel; never a parcel identity rule. */
final class PickupSourceGroups {
    static final class Entry {
        final String code,label,accountId,location,eventAt,seenAt,status,health,sourceId;
        final boolean eligible,fallbackEligible,absentKnown,absent,querySuspended;
        Entry(String code,String label,String accountId,String location,String eventAt,String seenAt,String status,boolean eligible) {
            this(code,label,accountId,location,eventAt,seenAt,status,eligible,"",false,false,false,false,"");
        }
        Entry(String code,String label,String accountId,String location,String eventAt,String seenAt,String status,boolean eligible,String health,boolean fallbackEligible,boolean absentKnown,boolean absent,boolean querySuspended) {this(code,label,accountId,location,eventAt,seenAt,status,eligible,health,fallbackEligible,absentKnown,absent,querySuspended,"");}
        Entry(String code,String label,String accountId,String location,String eventAt,String seenAt,String status,boolean eligible,String health,boolean fallbackEligible,boolean absentKnown,boolean absent,boolean querySuspended,String sourceId) {
            this.code=code==null?"":code.trim();this.label=label;this.accountId=accountId;this.location=location;
            this.eventAt=eventAt;this.seenAt=seenAt;this.status=status;this.eligible=eligible;this.health=health;
            this.fallbackEligible=fallbackEligible;this.absentKnown=absentKnown;this.absent=absent;this.querySuspended=querySuspended;this.sourceId=sourceId;
        }
    }
    static final class Group {
        final String code;
        final List<Entry> sources=new ArrayList<>();
        Group(String code){this.code=code;}
    }
    static List<Group> withinParcel(List<Entry> entries) {
        Map<String,Group> grouped=new LinkedHashMap<>();
        for(Entry entry:entries) {
            if(entry==null||!FeedLogic.usablePickupCode(entry.code))continue;
            Group group=grouped.get(entry.code);
            if(group==null){group=new Group(entry.code);grouped.put(entry.code,group);}
            // Keep each source's account/location/time, even when codes coincide.
            group.sources.add(entry);
        }
        return new ArrayList<>(grouped.values());
    }
    static String evidenceCaption(Entry source) {
        if("collected".equals(source.status))return "该来源已取／已签收 · 历史取件码";
        if(source.querySuspended||"paused".equals(source.health))return "来源已停用 · 上次取件信息";
        if(source.absentKnown&&source.absent)return "该来源本轮未列出 · 不据此判定已取";
        if(source.eligible&&"pending".equals(source.status))return "当前取件码来源";
        if(source.fallbackEligible)return "上次有效码 · "+(source.health.matches("ready|success")?"当前可用性待确认":"当前查询异常");
        return "来源提供的码 · 当前可用性待确认";
    }
    static String healthCaption(String health) {
        if(health==null)return "未提供明确查询状态";
        if(health.matches("ready|success"))return "查询正常";
        if(health.matches("partial|incomplete|pagination"))return "部分查询结果";
        if(health.matches("auth|auth_required|auth_expired|authentication|expired"))return "授权需处理";
        if(health.matches("verification|verification_required"))return "需要官方验证";
        if(health.matches("network|network_error"))return "平台连接失败";
        if(health.matches("upstream|upstream_error|error|unavailable|unsupported|config|invalid_input"))return "平台响应异常";
        if(health.matches("invalid_response|schema|protocol"))return "平台返回格式异常";
        if(health.matches("rate_limit|rate_limited"))return "平台暂时限制查询";
        if(health.equals("paused"))return "来源已停用";
        if(health.equals("terms_required"))return "需要确认平台条款";
        if(health.matches("new|disconnected|unconnected"))return "尚未连接平台";
        if(health.matches("syncing|waiting|connected"))return "尚未查询完成";
        return "未提供明确查询状态";
    }
}
