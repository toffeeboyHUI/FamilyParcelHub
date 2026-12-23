package com.familyparcel.app;

import org.json.JSONArray;
import org.json.JSONObject;
import java.net.URI;

/** A separate refresh-only capability. It grants no account, file-management, or NAS administrator actions. */
final class RemoteRefresh {
    static final String CONFIG_FILE="mobile-refresh-config.json",STATUS_FILE="refresh-status.json";
    static final int MAX_CONFIG=16384,MAX_STATUS=16384;
    static final class Config {
        final String collectionUrl,initUrl,password,keyId,key,statusFilename;
        Config(JSONObject data)throws Exception{
            if(data.optInt("schema_version",0)!=1||!"fn_collection".equals(data.optString("kind")))throw new Exception("invalid");
            collectionUrl=data.optString("collection_url","");initUrl=data.optString("collection_init_url","");password=FeedTransport.boundedKey(data.optString("password",""));keyId=data.optString("key_id","");key=data.optString("key","");statusFilename=data.optString("status_filename","");
            URI url=new URI(collectionUrl),init=new URI(initUrl);
            if(!FnShareTransport.Session.officialRoute(url)||!url.getPath().matches("/s/[A-Za-z0-9_-]{1,100}/?")||url.getRawQuery()!=null||!FnShareTransport.Session.officialRoute(init)||!ManagementActivity.sameOrigin(url,init)||!"/trimcon".equals(init.getPath())||init.getRawQuery()!=null||!keyId.matches("[0-9a-f]{16}")||!key.matches("[A-Za-z0-9_-]{43}")||!STATUS_FILE.equals(statusFilename))throw new Exception("invalid");
        }
        JSONObject json()throws Exception{return new JSONObject().put("schema_version",1).put("kind","fn_collection").put("collection_url",collectionUrl).put("collection_init_url",initUrl).put("password",password).put("key_id",keyId).put("key",key).put("status_filename",statusFilename);}
    }
    static final class Status {
        final String requestId,status,message,refreshId;final int retryAfter;final FeedData.Refresh refresh;
        Status(String json,String requestedId)throws Exception{
            JSONObject root=new JSONObject(json);if(root.optInt("schema_version",0)!=1||!requestedId.matches("[0-9a-f]{32}"))throw new Exception("invalid");
            JSONArray entries=root.optJSONArray("requests");if(entries==null||entries.length()>100)throw new Exception("invalid");JSONObject found=null;
            for(int i=0;i<entries.length();i++){JSONObject item=entries.optJSONObject(i);if(item!=null&&requestedId.equals(item.optString("request_id"))){if(found!=null)throw new Exception("invalid");found=item;}}
            requestId=requestedId;
            if(found==null){status="waiting";message="请求已送达，等待 NAS 接收";refreshId="";retryAfter=0;refresh=null;return;}
            status=found.optString("status","");message=found.optString("message","");refreshId=found.optString("refresh_id","");retryAfter=Math.max(0,Math.min(3600,found.optInt("retry_after_seconds",0)));
            if(!status.matches("started|queued|coalesced|cooldown|rejected")||message.length()>4000||(!refreshId.isEmpty()&&!refreshId.matches("[A-Za-z0-9_-]{1,100}")))throw new Exception("invalid");
            if(status.matches("started|queued|coalesced")&&refreshId.isEmpty())throw new Exception("invalid");
            JSONObject task=root.optJSONObject("refresh");FeedData.Refresh candidate=task==null?null:new FeedData.Refresh(task);
            JSONObject terminal=found.optJSONObject("refresh");FeedData.Refresh saved=terminal==null?null:new FeedData.Refresh(terminal);
            if(saved!=null&&saved.terminal()&&!refreshId.isEmpty()&&refreshId.equals(saved.id))candidate=saved;
            refresh=candidate!=null&&!refreshId.isEmpty()&&refreshId.equals(candidate.id)?candidate:null;
        }
        boolean terminal(){return status.equals("rejected")||status.equals("cooldown")||(refresh!=null&&refresh.terminal());}
        String notice(){
            if(status.equals("waiting"))return message;
            if(status.equals("rejected"))return "NAS 未受理本次请求；"+message;
            if(status.equals("cooldown"))return "此次未发起新查询；NAS 当前处于冷却。"+message+(retryAfter>0?"（约 "+retryAfter+" 秒后可重试）":"");
            if(refresh!=null&&refresh.terminal())return refresh.state.equals("failed")?"本轮查询未完成，已有包裹继续保留。":"本轮查询结束：成功 "+refresh.succeeded+"，失败 "+refresh.failed+"，跳过 "+refresh.skipped+"。";
            return status.equals("queued")?"NAS 已接收，请求排队中。":status.equals("coalesced")?"NAS 已接收，已合并到正在进行的查询。":"NAS 已接收，正在向平台查询。";
        }
    }
}
