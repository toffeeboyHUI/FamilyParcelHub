package com.familyparcel.app;

import android.net.Uri;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Official fnOS share visitor flow; no NAS or platform account sessions are accepted. */
final class FnShareTransport {
    private Session session;
    private String failedConnection="";
    private long blockedUntil;

    synchronized FeedTransport.Result fetch(FeedTransport.Config config) throws Exception {
        String body=new String(fetchBytes(config,config.remoteFilename,FeedTransport.MAX_BYTES),StandardCharsets.UTF_8);
        FeedData data;try{data=new FeedData(body);}catch(Exception malformed){throw new Exception("invalid");}
        return new FeedTransport.Result(data,body,"飞牛远程只读");
    }
    synchronized byte[] fetchBytes(FeedTransport.Config config,String filename,int maxBytes)throws Exception{
        if(!filename.matches("[A-Za-z0-9_.-]{1,150}"))throw new Exception("invalid");
        String identity=config.remoteUrl+"\n"+config.remotePassword+"\n"+config.remoteInitUrl;
        if(identity.equals(failedConnection)&&System.currentTimeMillis()<blockedUntil)throw new Exception("auth");
        try{
            if(session==null||!identity.equals(session.identity))session=new Session(config,identity);
            byte[] body;
            try{body=session.fetchFile(filename,maxBytes);}
            catch(VisitorExpired expired){session=new Session(config,identity);body=session.fetchFile(filename,maxBytes);}
            failedConnection="";blockedUntil=0;return body;
        }catch(Exception error){
            if("auth".equals(error.getMessage())){failedConnection=identity;blockedUntil=System.currentTimeMillis()+300000;session=null;}
            throw error;
        }
    }
    private static final class VisitorExpired extends Exception {}
    static class Session {
        final String identity,shareId,password;
        String origin;
        URI base;
        final java.net.CookieManager cookieJar=new java.net.CookieManager(null,java.net.CookiePolicy.ACCEPT_ORIGINAL_SERVER);
        String token="",salt="",listKey="",passwordKey="";
        final SecureRandom random=new SecureRandom();
        final String initialPage;
        Session(FeedTransport.Config config,String identity)throws Exception{this(config,identity,true);}
        Session(FeedTransport.Config config,String identity,boolean shareRead)throws Exception{
            this.identity=identity;URI share=new URI(config.remoteUrl);
            if(!"https".equalsIgnoreCase(share.getScheme())||share.getRawQuery()!=null||share.getRawFragment()!=null||share.getUserInfo()!=null)throw new Exception("invalid");
            Matcher route=Pattern.compile("^/s/([A-Za-z0-9_-]{1,100})/?$").matcher(share.getPath());
            if(!route.matches())throw new Exception("invalid");
            shareId=route.group(1);origin=new URI("https",null,share.getHost(),share.getPort(),null,null,null).toString();base=new URI(origin+"/");password=config.remotePassword;initialPage=route(share,config.remoteInitUrl);if(shareRead)prepare(initialPage);
        }
        String route(URI entry,String initValue)throws Exception{
            if(!officialRoute(entry))throw new Exception("invalid");URI init=initValue.isEmpty()?entry.resolve("/trimcon"):new URI(initValue);
            if(!officialRoute(init)||!ManagementActivity.sameOrigin(entry,init)||!"/trimcon".equals(init.getPath())||init.getRawQuery()!=null)throw new Exception("invalid");
            routeGet(init);URI current=entry;java.util.Set<String> visited=new java.util.HashSet<>();java.util.Map<String,Integer> visits=new java.util.HashMap<>();
            for(int i=0;i<4;i++){
                if(!officialRoute(current))throw new Exception("invalid_route_host_"+i);
                if(!current.getPath().matches("/s/"+Pattern.quote(shareId)+"/?"))throw new Exception("invalid_route_path_"+i);
                String cookieState=cookieJar.get(current,java.util.Collections.emptyMap()).toString();
                if(!visited.add(current.toString()+"\n"+digest("SHA-256",cookieState)))throw new Exception("invalid_route_loop_"+i);
                int attempts=visits.containsKey(current.toString())?visits.get(current.toString())+1:1;visits.put(current.toString(),attempts);if(attempts>2)throw new Exception("invalid_route_repeated_"+i);
                RouteResponse response=routeGet(current);
                if(response.status==200&&Pattern.compile("<script[^>]*id=[\"']share-data[\"']").matcher(response.text).find()){
                    origin=new URI("https",null,current.getHost(),current.getPort(),null,null,null).toString();base=new URI(origin+"/");return response.text;
                }
                if(response.status!=301&&response.status!=302&&response.status!=303&&response.status!=307&&response.status!=308)throw new Exception(response.status==200?"invalid":ReadFeedback.httpFailure(response.status));
                if(response.location==null||response.location.length()>4096)throw new Exception("invalid");current=current.resolve(response.location);
            }throw new Exception("invalid");
        }
        static boolean officialRoute(URI uri){String host=uri.getHost();return "https".equalsIgnoreCase(uri.getScheme())&&host!=null&&(host.equalsIgnoreCase("fnos.net")||host.toLowerCase(Locale.ROOT).endsWith(".fnos.net")||host.equalsIgnoreCase("share.fnnas.net"))&&uri.getUserInfo()==null&&uri.getFragment()==null;}
        static final class RouteResponse{int status;String text,location;}
        RouteResponse routeGet(URI target)throws Exception{
            HttpURLConnection connection=(HttpURLConnection)target.toURL().openConnection();
            try{
                connection.setConnectTimeout(10000);connection.setReadTimeout(15000);connection.setInstanceFollowRedirects(false);
                connection.setRequestProperty("Origin","https://fnos.net");connection.setRequestProperty("Referer","https://fnos.net/");connection.setRequestProperty("Accept","application/json, text/plain, */*");
                connection.setRequestProperty("Access-Control-Request-Private-Network","true");connection.setRequestProperty("Access-Control-Allow-Origin","*");connection.setRequestProperty("Access-Control-Allow-Methods","GET, POST, OPTIONS");installCookies(connection,target);
                RouteResponse response=new RouteResponse();response.status=connection.getResponseCode();response.location=connection.getHeaderField("Location");receiveCookies(connection,target);
                if(response.status>=200&&response.status<300){try(InputStream input=connection.getInputStream()){response.text=FeedTransport.readBody(input,2*1024*1024);}}else response.text="";return response;
            }finally{connection.disconnect();}
        }
        void installCookies(HttpURLConnection connection,URI target)throws Exception{
            for(Map.Entry<String,List<String>> header:cookieJar.get(target,java.util.Collections.emptyMap()).entrySet())if(header.getKey()!=null&&header.getKey().equalsIgnoreCase("Cookie"))connection.setRequestProperty("Cookie",String.join("; ",header.getValue()));
        }
        void receiveCookies(HttpURLConnection connection,URI target)throws Exception{
            for(Map.Entry<String,List<String>> header:connection.getHeaderFields().entrySet())if(header.getKey()!=null&&header.getKey().equalsIgnoreCase("Set-Cookie"))for(String value:header.getValue()){
                String name=value.split("=",2)[0].trim();if(name.matches("(?i)ost|osrt|fnos-token|fnos-long-token"))throw new Exception("invalid");
            }cookieJar.put(target,connection.getHeaderFields());
        }
        void prepare(String page)throws Exception{
            JSONObject metadata;try{metadata=new JSONObject(find(page,"<script[^>]*id=[\"']share-data[\"'][^>]*>(.*?)</script>",Pattern.DOTALL));}catch(Exception malformed){throw new Exception("invalid");}
            Matcher scripts=Pattern.compile("<script[^>]+src=[\"']([^\"']+)").matcher(page);String script="";
            while(scripts.find()){
                URI candidate=base.resolve(scripts.group(1));
                if(sameOrigin(candidate)&&candidate.getPath().startsWith("/s/static/")&&candidate.getPath().endsWith(".js")){script=candidate.toString();break;}
            }
            if(script.isEmpty())throw new Exception("invalid");
            String js=requestText("GET",script,null,false,8*1024*1024,"");
            String bytes=find(js,"Xve=.*?new Uint8Array\\(\\[([0-9,]+)\\]\\)",Pattern.DOTALL);
            salt=find(js,"u=\\[\"([^\"]+)\",s,l,c,o,e\\]",0);passwordKey=find(js,"tM,\\{apiKey:\"([^\"]+)\"\\}",0);
            String[] values=bytes.split(",");if(values.length<8||values.length>256)throw new Exception("invalid");
            byte[] decoded=new byte[values.length];for(int i=0;i<values.length;i++){int value=Integer.parseInt(values[i]);if(value<0||value>255)throw new Exception("invalid");decoded[i]=(byte)(value^247);}
            listKey=new String(decoded,StandardCharsets.UTF_8);
            if(!listKey.matches("[\\x20-\\x7E]{8,256}")||salt.length()>256||passwordKey.length()>256)throw new Exception("invalid");
            int code=metadata.optInt("code",-1);
            if(code==0){install(metadata);return;}
            if(code!=3000008)throw new Exception("auth");if(password.isEmpty())throw new Exception("auth");
            install(post("pwd",new JSONObject().put("shareId",shareId).put("passwd",digest("SHA-256",password)),true));
        }
        void install(JSONObject result)throws Exception{
            JSONObject data=result.optJSONObject("data");String value=data==null?"":data.optString("token","");
            if(result.optInt("code",-1)!=0||!value.matches("[A-Za-z0-9._~+/=-]{1,8192}"))throw new Exception("auth");token=value;
            java.net.HttpCookie guest=new java.net.HttpCookie(shareId,value);guest.setVersion(0);guest.setPath("/");guest.setDomain(base.getHost());guest.setSecure(true);cookieJar.getCookieStore().add(base,guest);
        }
        JSONObject post(String endpoint,JSONObject body,boolean passwordApi)throws Exception{
            if(!endpoint.matches("pwd|list|download"))throw new Exception("invalid");String path="/s/"+shareId+"/api/v1/share/"+endpoint,raw=body.toString();
            String nonce=String.valueOf(random.nextInt(900000)+100000),timestamp=String.valueOf(System.currentTimeMillis());
            String sign=digest("MD5",salt+"_"+path+"_"+nonce+"_"+timestamp+"_"+digest("MD5",Uri.decode(raw))+"_"+(passwordApi?passwordKey:listKey));
            String response=requestText("POST",path,raw,true,2*1024*1024,"nonce="+nonce+"&timestamp="+timestamp+"&sign="+sign);
            try{return new JSONObject(response);}catch(Exception malformed){throw new Exception("invalid");}
        }
        JSONArray list(String path,Object fileId)throws Exception{
            JSONObject body=new JSONObject().put("shareId",shareId).put("path",path);if(fileId!=null&&fileId!=JSONObject.NULL)body.put("fileId",fileId);
            JSONObject result=post("list",body,false);int code=result.optInt("code",-1);if(code==3000008)throw new VisitorExpired();if(code==3000009)throw new Exception("auth");
            JSONObject data=result.optJSONObject("data");JSONArray files=data==null?null:data.optJSONArray("files");if(code!=0||files==null||files.length()>200)throw new Exception("invalid");return files;
        }
        JSONObject select(JSONArray files,String filename)throws Exception{
            JSONObject selected=null;
            for(int i=0;i<files.length();i++){JSONObject item=files.optJSONObject(i);if(item!=null&&!directory(item)&&filename.equals(item.optString("file"))){if(selected!=null)throw new Exception("invalid");selected=item;}}return selected;
        }
        boolean directory(JSONObject item)throws Exception{Object value=item.opt("isDir");if(value instanceof Boolean)return(Boolean)value;if(value instanceof Number&&(((Number)value).intValue()==0||((Number)value).intValue()==1))return((Number)value).intValue()==1;throw new Exception("invalid");}
        byte[] fetchFile(String filename,int maxBytes)throws Exception{
            JSONArray listing=list("/",null);JSONObject item=select(listing,filename);
            if(item==null&&listing.length()==1){JSONObject folder=listing.optJSONObject(0);if(folder!=null&&directory(folder)&&"mobile-view".equals(folder.optString("file")))item=select(list(fullPath(folder),folder.opt("fileId")),filename);}
            if(item==null||item.opt("fileId")==null||item.opt("fileId")==JSONObject.NULL)throw new Exception("invalid");
            JSONObject result=post("download",new JSONObject().put("files",new JSONArray().put(new JSONObject().put("path",fullPath(item)).put("fileId",item.get("fileId")))).put("shareId",shareId).put("downloadFilename",filename),false);
            JSONObject data=result.optJSONObject("data");String returned=data==null?"":data.optString("path","");
            if(result.optInt("code",-1)!=0||returned.isEmpty())throw new Exception("invalid");URI download=base.resolve(returned);
            if(!sameOrigin(download)||download.getUserInfo()!=null||download.getFragment()!=null)throw new Exception("invalid");return request("GET",download.toString(),null,false,maxBytes,"");
        }
        String fullPath(JSONObject item)throws Exception{
            String parent=item.optString("path",""),name=item.optString("file","");
            if((!parent.isEmpty()&&!parent.startsWith("/"))||parent.contains("\u0000")||name.isEmpty()||name.contains("/")||name.contains("\\")||name.equals(".."))throw new Exception("invalid");
            String path=parent.replaceFirst("/+$","")+"/"+name;if(path.contains("/../")||path.contains("/./"))throw new Exception("invalid");return path;
        }
        String requestText(String method,String path,String body,boolean auth,int limit,String authx)throws Exception{return new String(request(method,path,body,auth,limit,authx),StandardCharsets.UTF_8);}
        byte[] request(String method,String path,String body,boolean auth,int limit,String authx)throws Exception{
            URI target=base.resolve(path);if(!sameOrigin(target)||target.getUserInfo()!=null||target.getFragment()!=null)throw new Exception("invalid");HttpURLConnection connection=(HttpURLConnection)target.toURL().openConnection();
            try{
                connection.setConnectTimeout(10000);connection.setReadTimeout(15000);connection.setInstanceFollowRedirects(false);connection.setRequestMethod(method);
                connection.setRequestProperty("User-Agent","FamilyParcelAndroid/0.1.0");connection.setRequestProperty("Origin",origin);connection.setRequestProperty("Referer",origin+"/s/"+shareId);connection.setRequestProperty("Cache-Control","no-cache");
                installCookies(connection,target);
                if(auth&&!token.isEmpty())connection.setRequestProperty("Auth",token);if(!authx.isEmpty())connection.setRequestProperty("authx",authx);
                if(body!=null){byte[] bytes=body.getBytes(StandardCharsets.UTF_8);connection.setDoOutput(true);connection.setRequestProperty("Content-Type","application/json");connection.setFixedLengthStreamingMode(bytes.length);try(OutputStream output=connection.getOutputStream()){output.write(bytes);}}
                int code=connection.getResponseCode();if(code==401||code==403)throw new Exception("auth");if(code!=200)throw new Exception(ReadFeedback.httpFailure(code));
                receiveCookies(connection,target);
                if(connection.getContentLengthLong()>limit)throw new Exception("invalid");
                try(InputStream stream=connection.getInputStream();java.io.ByteArrayOutputStream output=new java.io.ByteArrayOutputStream()){
                    byte[] buffer=new byte[16384];int count;while((count=stream.read(buffer))>=0){if(output.size()+count>limit)throw new Exception("invalid");output.write(buffer,0,count);}return output.toByteArray();
                }
            }finally{connection.disconnect();}
        }
        boolean sameOrigin(URI target){return "https".equalsIgnoreCase(target.getScheme())&&base.getHost().equalsIgnoreCase(target.getHost())&&effectivePort(base)==effectivePort(target);}
        static int effectivePort(URI uri){return uri.getPort()==-1?443:uri.getPort();}
        static String find(String input,String expression,int flags)throws Exception{Matcher match=Pattern.compile(expression,flags).matcher(input);if(!match.find())throw new Exception("invalid");return match.group(1);}
        static String digest(String name,String input)throws Exception{byte[] bytes=MessageDigest.getInstance(name).digest(input.getBytes(StandardCharsets.UTF_8));StringBuilder text=new StringBuilder(bytes.length*2);for(byte value:bytes)text.append(String.format(Locale.ROOT,"%02x",value&255));return text.toString();}
    }
}
