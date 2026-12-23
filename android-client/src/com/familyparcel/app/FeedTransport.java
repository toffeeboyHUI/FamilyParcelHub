package com.familyparcel.app;

import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** Feed reads and explicit LAN household actions. No platform sessions or TLS exceptions. */
class FeedTransport {
    static final int MAX_BYTES = 8 * 1024 * 1024;
    private final FnShareTransport fnShare = new FnShareTransport();
    static final class Config {
        RemoteRefresh.Config refreshConfig;
        boolean refreshProvided;
        String localUrl = "", localKey = "", remoteUrl = "", remoteKey = "", remoteKind = "json", remotePassword = "", remoteFilename="latest.json",managementUrl="",remoteInitUrl="";
        Config() {}
        Config(JSONObject object) {
            localUrl = FeedLogic.safeEndpoint(object.optString("local_url", ""));
            remoteUrl = FeedLogic.safeEndpoint(object.optString("remote_url", ""));
            localKey = boundedKey(object.optString("local_key", ""));
            remoteKey = boundedKey(object.optString("remote_key", ""));
            remoteKind = object.optString("remote_kind", "json");
            remotePassword = boundedKey(object.optString("remote_password", ""));
            String name=object.optString("remote_filename", "latest.json");
            if(name.matches("[A-Za-z0-9_.-]{1,100}\\.json"))remoteFilename=name;
            managementUrl=FeedLogic.safeEndpoint(object.optString("management_url", ""));
            remoteInitUrl=FeedLogic.safeEndpoint(object.optString("remote_init_url", ""));
            refreshProvided=object.has("refresh_config");JSONObject refresh=object.optJSONObject("refresh_config");if(refresh!=null)try{refreshConfig=new RemoteRefresh.Config(refresh);}catch(Exception invalidCapability){}
        }
        JSONObject json() throws Exception {
            JSONObject value = new JSONObject();
            value.put("local_url", localUrl); value.put("local_key", localKey);
            value.put("remote_url", remoteUrl); value.put("remote_key", remoteKey); value.put("remote_kind", remoteKind);
            value.put("remote_password", remotePassword);
            value.put("remote_filename",remoteFilename);
            value.put("management_url",managementUrl);
            value.put("remote_init_url",remoteInitUrl);
            if(refreshConfig!=null)value.put("refresh_config",refreshConfig.json());
            return value;
        }
        boolean configured() { return !localUrl.isEmpty() || !remoteUrl.isEmpty(); }
        boolean sameReadConnection(Config other){return remoteKind.equals(other.remoteKind)&&remoteUrl.equals(other.remoteUrl)&&remoteInitUrl.equals(other.remoteInitUrl)&&remotePassword.equals(other.remotePassword);}
        Config retainRefreshFrom(Config previous){if(!refreshProvided&&refreshConfig==null&&sameReadConnection(previous))refreshConfig=previous.refreshConfig;return this;}
    }
    RemoteRefresh.Config fetchRefreshConfig(Config config)throws Exception{
        if(!"fn_share".equals(config.remoteKind)||config.remoteUrl.isEmpty())throw new Exception("unconfigured");
        return new RemoteRefresh.Config(new JSONObject(new String(fnShare.fetchBytes(config,RemoteRefresh.CONFIG_FILE,RemoteRefresh.MAX_CONFIG),StandardCharsets.UTF_8)));
    }
    RemoteRefresh.Status fetchRefreshStatus(Config config,String requestId)throws Exception{
        if(config.refreshConfig==null)throw new Exception("unconfigured");
        return new RemoteRefresh.Status(new String(fnShare.fetchBytes(config,config.refreshConfig.statusFilename,RemoteRefresh.MAX_STATUS),StandardCharsets.UTF_8),requestId);
    }
    static final class Result {
        final FeedData data; final String json, channel;
        Result(FeedData data, String json, String channel) { this.data = data; this.json = json; this.channel = channel; }
    }
    static final class RefreshResponse {
        final String status;final int retryAfter;final FeedData.Refresh refresh;
        RefreshResponse(JSONObject json)throws Exception{
            status=json.optString("status","");retryAfter=Math.max(0,Math.min(3600,json.optInt("retry_after_seconds",0)));
            JSONObject progress=json.optJSONObject("refresh");
            if(!json.optBoolean("ok",false)||!status.matches("started|queued|coalesced|cooldown")||progress==null)throw new Exception("invalid");refresh=new FeedData.Refresh(progress);
            if(!status.equals("cooldown")&&refresh.id.isEmpty())throw new Exception("invalid");
        }
    }
    RefreshResponse requestPlatformRefresh(Config config)throws Exception{
        java.net.URI local=new java.net.URI(config.localUrl);
        if(!FeedLogic.isPrivateHost(local.getHost())||FeedLogic.safeEndpoint(config.localUrl).isEmpty())throw new Exception("local_only");
        java.net.URI target=local.resolve("/api/mobile-refresh");
        HttpURLConnection connection=(HttpURLConnection)target.toURL().openConnection();
        try{
            connection.setConnectTimeout(2200);connection.setReadTimeout(8000);connection.setInstanceFollowRedirects(false);connection.setRequestMethod("POST");
            connection.setRequestProperty("Content-Type","application/json");connection.setRequestProperty("Accept","application/json");connection.setRequestProperty("Cache-Control","no-cache");
            String origin=new java.net.URI(local.getScheme(),null,local.getHost(),local.getPort(),null,null,null).toString();connection.setRequestProperty("Origin",origin);
            // LAN trust authorizes this one read-query action. A read-only Bearer never acquires POST powers.
            connection.setDoOutput(true);connection.setFixedLengthStreamingMode(2);
            try(java.io.OutputStream output=connection.getOutputStream()){output.write(new byte[]{'{','}'});}
            int status=connection.getResponseCode();if(status==401||status==403)throw new Exception("local_only");if(status==404)throw new Exception("refresh_unavailable");if(status!=200&&status!=202)throw new Exception(ReadFeedback.httpFailure(status));
            try(InputStream stream=connection.getInputStream()){return new RefreshResponse(new JSONObject(readBody(stream,32768)));}
        }finally{connection.disconnect();}
    }
    static String boundedKey(String text) {
        if (text == null || text.length() > 4096 || text.indexOf('\r') >= 0 || text.indexOf('\n') >= 0) return "";
        return text.trim();
    }
    /** Explicit household ledger write. Never use read tokens or fall back to a remote share. */
    void setCollected(Config config,String parcelId,boolean collected)throws Exception{
        java.net.URI local=new java.net.URI(config.localUrl);
        if(!FeedLogic.isPrivateHost(local.getHost())||FeedLogic.safeEndpoint(config.localUrl).isEmpty())throw new Exception("local_only");
        if(parcelId==null||!parcelId.matches("[A-Za-z0-9_-]{1,128}"))throw new Exception("invalid");
        HttpURLConnection connection=(HttpURLConnection)local.resolve("/api/parcels/"+parcelId).toURL().openConnection();
        try{
            connection.setConnectTimeout(2200);connection.setReadTimeout(8000);connection.setInstanceFollowRedirects(false);connection.setRequestMethod("PATCH");
            connection.setRequestProperty("Content-Type","application/json");connection.setRequestProperty("Accept","application/json");
            connection.setRequestProperty("Origin",new java.net.URI(local.getScheme(),null,local.getHost(),local.getPort(),null,null,null).toString());
            byte[] body=new JSONObject().put("collected",collected).toString().getBytes(StandardCharsets.UTF_8);
            connection.setDoOutput(true);connection.setFixedLengthStreamingMode(body.length);try(java.io.OutputStream output=connection.getOutputStream()){output.write(body);}
            int status=connection.getResponseCode();if(status==401||status==403)throw new Exception("local_only");if(status==404)throw new Exception("not_found");if(status!=200)throw new Exception(ReadFeedback.httpFailure(status));
            try(InputStream input=connection.getInputStream()){JSONObject response=new JSONObject(readBody(input,4096));if(!Boolean.TRUE.equals(response.opt("ok")))throw new Exception("invalid");}
        }finally{connection.disconnect();}
    }
    boolean addManualPickup(Config config, JSONObject pickup) throws Exception {
        java.net.URI local = new java.net.URI(config.localUrl);
        if (!FeedLogic.isPrivateHost(local.getHost()) || FeedLogic.safeEndpoint(config.localUrl).isEmpty()) {
            throw new Exception("local_only");
        }
        HttpURLConnection request = (HttpURLConnection) local.resolve("/api/manual-pickups").toURL().openConnection();
        try {
            request.setConnectTimeout(2500);
            request.setReadTimeout(8000);
            request.setInstanceFollowRedirects(false);
            request.setRequestMethod("POST");
            request.setRequestProperty("Content-Type", "application/json");
            request.setRequestProperty("Accept", "application/json");
            request.setRequestProperty("Origin", new java.net.URI(local.getScheme(), null,
                local.getHost(), local.getPort(), null, null, null).toString());
            byte[] body = pickup.toString().getBytes(StandardCharsets.UTF_8);
            request.setDoOutput(true);
            request.setFixedLengthStreamingMode(body.length);
            try (java.io.OutputStream output = request.getOutputStream()) {
                output.write(body);
            }
            int status = request.getResponseCode();
            if (status == 401 || status == 403) throw new Exception("local_only");
            if (status == 422) throw new Exception("invalid_pickup");
            if (status != 200) throw new Exception(ReadFeedback.httpFailure(status));
            try (InputStream input = request.getInputStream()) {
                JSONObject saved = new JSONObject(readBody(input, 4096));
                if (!Boolean.TRUE.equals(saved.opt("ok")) || !(saved.opt("created") instanceof Boolean)
                        || !saved.optString("id").matches("manual-[a-f0-9]{24}")) {
                    throw new Exception("invalid");
                }
                return saved.getBoolean("created");
            }
        } finally {
            request.disconnect();
        }
    }

    static final class OrderConflict extends Exception {
        final FeedData.PhoneOrder current;
        OrderConflict(FeedData.PhoneOrder current){super("order_conflict");this.current=current;}
    }
    FeedData.PhoneOrder phoneOrder(Config config)throws Exception{return phoneOrderRequest(config,null);}
    FeedData.PhoneOrder savePhoneOrder(Config config,String mode,long revision,java.util.List<String> phoneIds)throws Exception{
        if(!PhoneOrderLogic.mode(mode)||revision<0||revision>9007199254740991L||phoneIds!=null&&(!mode.equals("manual")||!PhoneOrderLogic.validIds(phoneIds)))throw new Exception("invalid");
        JSONObject body=new JSONObject().put("mode",mode).put("revision",revision);if(phoneIds!=null)body.put("phone_ids",new org.json.JSONArray(phoneIds));return phoneOrderRequest(config,body);
    }
    private FeedData.PhoneOrder phoneOrderRequest(Config config,JSONObject body)throws Exception{
        java.net.URI local=new java.net.URI(config.localUrl);if(!FeedLogic.isPrivateHost(local.getHost())||FeedLogic.safeEndpoint(config.localUrl).isEmpty())throw new Exception("local_only");
        HttpURLConnection connection=(HttpURLConnection)local.resolve("/api/phones/order").toURL().openConnection();
        try{
            connection.setConnectTimeout(2200);connection.setReadTimeout(8000);connection.setInstanceFollowRedirects(false);connection.setRequestMethod(body==null?"GET":"PUT");
            connection.setRequestProperty("Accept","application/json");connection.setRequestProperty("Cache-Control","no-cache");connection.setRequestProperty("Origin",new java.net.URI(local.getScheme(),null,local.getHost(),local.getPort(),null,null,null).toString());
            // Trusted household LAN authorizes management. Never send the read
            // token or retry this action through a share/refresh-only capability.
            if(body!=null){byte[] bytes=body.toString().getBytes(StandardCharsets.UTF_8);connection.setRequestProperty("Content-Type","application/json");connection.setDoOutput(true);connection.setFixedLengthStreamingMode(bytes.length);try(java.io.OutputStream output=connection.getOutputStream()){output.write(bytes);}}
            int status=connection.getResponseCode();if(status==401||status==403)throw new Exception("local_only");if(status==404||status==503)throw new Exception("order_unavailable");
            if(status==409){try(InputStream input=connection.getErrorStream()){if(input==null)throw new Exception("invalid");throw new OrderConflict(new FeedData.PhoneOrder(new JSONObject(readBody(input,131072))));}}
            if(status!=200)throw new Exception(ReadFeedback.httpFailure(status));try(InputStream input=connection.getInputStream()){JSONObject result=new JSONObject(readBody(input,131072));if(!Boolean.TRUE.equals(result.opt("ok")))throw new Exception("invalid");return new FeedData.PhoneOrder(result);}
        }finally{connection.disconnect();}
    }
    JSONObject requestAccountQuery(Config config,String accountId)throws Exception{
        if(accountId==null||!accountId.matches("[A-Za-z0-9_-]{1,100}"))throw new Exception("invalid");java.net.URI local=new java.net.URI(config.localUrl);if(!FeedLogic.isPrivateHost(local.getHost())||FeedLogic.safeEndpoint(config.localUrl).isEmpty())throw new Exception("local_only");
        HttpURLConnection c=(HttpURLConnection)local.resolve("/api/accounts/"+accountId+"/sync").toURL().openConnection();try{
            c.setConnectTimeout(2200);c.setReadTimeout(8000);c.setInstanceFollowRedirects(false);c.setRequestMethod("POST");c.setRequestProperty("Accept","application/json");c.setRequestProperty("Cache-Control","no-cache");c.setRequestProperty("Origin",new java.net.URI(local.getScheme(),null,local.getHost(),local.getPort(),null,null,null).toString());c.setRequestProperty("Content-Type","application/json");c.setDoOutput(true);c.setFixedLengthStreamingMode(2);try(java.io.OutputStream body=c.getOutputStream()){body.write("{}".getBytes(StandardCharsets.UTF_8));}
            int code=c.getResponseCode();if(code==401||code==403)throw new Exception("local_only");if(code==409)throw new Exception("needs_verification");if(code!=200&&code!=202)throw new Exception(ReadFeedback.httpFailure(code));try(InputStream in=c.getInputStream()){JSONObject reply=new JSONObject(readBody(in,16384));if(!Boolean.TRUE.equals(reply.opt("ok"))||!reply.optString("status").matches("started|queued|coalesced|cooldown")||!(reply.opt("accepted") instanceof Boolean)||reply.optBoolean("accepted")!=reply.optString("status").matches("started|queued"))throw new Exception("invalid");return reply;}
        }finally{c.disconnect();}
    }
    Result fetchLocal(Config config)throws Exception{
        java.net.URI local=new java.net.URI(config.localUrl);if(!FeedLogic.isPrivateHost(local.getHost())||FeedLogic.safeEndpoint(config.localUrl).isEmpty())throw new Exception("local_only");return get(config.localUrl,config.localKey,true);
    }
    Result fetch(Config config) throws Exception {
        if (!config.configured()) throw new Exception("unconfigured");
        String failure = "request";
        if (!config.localUrl.isEmpty()) {
            try { return get(config.localUrl, config.localKey, true); }
            catch (Exception ex) { failure = ReadFeedback.preferFailure(failure,errorCode(ex)); }
        }
        if (!config.remoteUrl.isEmpty()) {
            try {
                if ("fn_share".equals(config.remoteKind)) return fnShare.fetch(config);
                return get(config.remoteUrl, config.remoteKey, false);
            }
            catch (Exception ex) { failure = ReadFeedback.preferFailure(failure,errorCode(ex)); }
        }
        throw new Exception(failure);
    }
    Config bootstrap(String endpoint) throws Exception {
        String allowed = FeedLogic.safeEndpoint(endpoint);
        if (allowed.isEmpty() || !FeedLogic.isPrivateHost(new URL(allowed).getHost())) throw new Exception("invalid");
        HttpURLConnection connection = (HttpURLConnection) new URL(allowed).openConnection();
        try {
            connection.setConnectTimeout(2200); connection.setReadTimeout(5000); connection.setInstanceFollowRedirects(false);
            connection.setRequestProperty("Accept", "application/json");
            int status=connection.getResponseCode();if (status != 200) throw new Exception(ReadFeedback.httpFailure(status));
            String json;
            try (InputStream stream = connection.getInputStream()) { json = readBody(stream, 16384); }
            Config config = new Config(new JSONObject(json));
            if (!config.configured()) throw new Exception("invalid");
            return config;
        } finally { connection.disconnect(); }
    }
    static String readBody(InputStream stream, int max) throws Exception {
        try (ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[16384]; int count;
            while ((count = stream.read(buffer)) >= 0) {
                if (output.size() + count > max) throw new Exception("invalid");
                output.write(buffer, 0, count);
            }
            return output.toString(StandardCharsets.UTF_8.name());
        }
    }
    private Result get(String endpoint, String key, boolean local) throws Exception {
        if (FeedLogic.safeEndpoint(endpoint).isEmpty()) throw new Exception("invalid");
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(endpoint).openConnection();
            connection.setConnectTimeout(local ? 2200 : 10000); connection.setReadTimeout(12000);
            connection.setInstanceFollowRedirects(false); connection.setRequestMethod("GET");
            connection.setRequestProperty("Accept", "application/json");
            connection.setRequestProperty("Cache-Control", "no-cache");
            connection.setRequestProperty("User-Agent", "FamilyParcelAndroid/0.1.1");
            if (!key.isEmpty()) connection.setRequestProperty("Authorization", "Bearer " + key);
            int response = connection.getResponseCode();
            if (response == 401 || response == 403) throw new Exception("auth");
            if (response != 200) throw new Exception(ReadFeedback.httpFailure(response));
            if (connection.getContentLengthLong() > MAX_BYTES) throw new Exception("invalid");
            String body;
            try (InputStream stream = connection.getInputStream(); ByteArrayOutputStream output = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[16384]; int count;
                while ((count = stream.read(buffer)) >= 0) {
                    if (output.size() + count > MAX_BYTES) throw new Exception("invalid");
                    output.write(buffer, 0, count);
                }
                body = output.toString(StandardCharsets.UTF_8.name());
            }
            FeedData data;
            try { data = new FeedData(body); } catch (Exception ex) { throw new Exception("invalid"); }
            return new Result(data, body, local ? "家中直连" : "远程只读");
        } finally { if (connection != null) connection.disconnect(); }
    }
    static String errorCode(Exception error) {
        return ReadFeedback.errorCode(error);
    }
}
