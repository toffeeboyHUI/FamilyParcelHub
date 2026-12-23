package com.familyparcel.app;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

/** In-memory, read-only change feedback for one explicitly requested query. */
final class RefreshChanges {
    static final class Entry {
        final boolean pickup,collected,manual;
        final String business;
        Entry(boolean pickup,boolean collected,String business){this(pickup,collected,false,business);}
        Entry(boolean pickup,boolean collected,boolean manual,String business){this.pickup=pickup;this.collected=collected;this.manual=manual;this.business=business==null?"":business;}
    }
    private Map<String,Entry> before;
    private int generation;
    private String binding="",task="",latest="",notice="";
    private boolean terminal,attached;

    void clear(){before=null;binding="";task="";latest="";notice="";terminal=false;attached=false;}
    boolean active(){return before!=null&&!terminal;}
    String notice(){return notice;}
    void begin(int generation,String binding,String generated,Map<String,Entry> snapshot){
        clear();if(snapshot==null||binding==null||binding.isEmpty()||FeedLogic.queryInstant(generated)==null)return;
        this.generation=generation;this.binding=binding;latest=generated==null?"":generated;before=new LinkedHashMap<>(snapshot);
    }
    void bind(String id){bind(id,false);}
    void bind(String id,boolean coalesced){if(before==null||id==null||!id.matches("[A-Za-z0-9_-]{1,100}"))return;if(task.isEmpty())task=id;if(task.equals(id))attached|=coalesced;}
    void observe(int generation,String binding,String id,String state,String generated,Map<String,Entry> snapshot){
        if(before==null)return;
        if(this.generation!=generation||!this.binding.equals(binding)){clear();return;}
        if(task.isEmpty()||!task.equals(id)){if(terminal&&id!=null&&!id.isEmpty()&&!task.equals(id))clear();return;}
        // A retained task receipt may outlive the job. Later scheduled account updates are not this request.
        if(terminal||snapshot==null||state==null||!state.matches("queued|running|completed|failed"))return;
        Instant previous=FeedLogic.queryInstant(latest),incoming=FeedLogic.queryInstant(generated);
        if(incoming==null)return;
        if(previous!=null&&incoming!=null&&incoming.isBefore(previous))return;
        if(incoming!=null)latest=generated;
        int added=0,taken=0,changed=0;
        for(Map.Entry<String,Entry> row:snapshot.entrySet()){
            Entry old=before.get(row.getKey()),next=row.getValue();if(next==null)continue;
            if(next.manual||old!=null&&old.manual)continue;
            if(next.pickup&&(old==null||!old.pickup)){added++;continue;}
            // Disappearing records, manual confirmation and newly discovered history never prove pickup.
            if(old!=null&&next.collected&&!old.collected){taken++;continue;}
            if(old!=null&&!old.business.equals(next.business))changed++;
        }
        terminal=state.matches("completed|failed");
        String prefix=terminal?(attached?"合并查询后清单变化：":"本次清单变化："):(attached?"合并后已返回变化：":"已返回变化：");
        notice=added+taken+changed==0?(terminal?(attached?"合并后未发现包裹变化":"本次未发现包裹变化"):"已返回记录暂未变化"):prefix+"新增待取 "+added+" · 已取 "+taken+" · 物流变化 "+changed;
        if(state.equals("failed"))notice+="；部分查询未完成";
    }
}
