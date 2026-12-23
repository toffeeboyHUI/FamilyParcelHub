package com.familyparcel.app;

import org.json.JSONObject;
import java.net.HttpURLConnection;
import java.nio.charset.StandardCharsets;

/** Official guest file collection, confined to one tiny signed refresh command in a separate collection. */
class FnUploadTransport {
    private CollectionSession session;private String failedIdentity="";private long blockedUntil;
    synchronized void deliver(RemoteRefresh.Config capability,RefreshCommand command)throws Exception{
        byte[] bytes=command.bytes();if(bytes.length>2048||!command.filename().matches("refresh-[0-9a-f]{32}\\.json"))throw new Exception("invalid");
        String identity=capability.collectionUrl+"\n"+capability.initUrl+"\n"+capability.password;
        if(identity.equals(failedIdentity)&&System.currentTimeMillis()<blockedUntil)throw new Exception("auth");
        try{if(session==null||!session.identity.equals(identity))session=new CollectionSession(capability,identity);try{session.upload(command.filename(),bytes);}catch(ExpiredBeforeUpload expired){session=new CollectionSession(capability,identity);session.upload(command.filename(),bytes);}failedIdentity="";blockedUntil=0;}
        catch(Exception error){if("auth".equals(error.getMessage())){session=null;failedIdentity=identity;blockedUntil=System.currentTimeMillis()+300000;}throw error;}
    }
    private static final class ExpiredBeforeUpload extends Exception {}
    static final class CollectionSession extends FnShareTransport.Session {
        CollectionSession(RemoteRefresh.Config capability,String identity)throws Exception{super(collectionConnection(capability),identity);}
        static FeedTransport.Config collectionConnection(RemoteRefresh.Config capability){FeedTransport.Config config=new FeedTransport.Config();config.remoteUrl=capability.collectionUrl;config.remoteInitUrl=capability.initUrl;config.remotePassword=capability.password;return config;}
        JSONObject call(String endpoint,String method,byte[] payload,String signedBody,String uploadToken,long offset,String boundary)throws Exception{
            if(!endpoint.matches("detail|precheck|file|status"))throw new Exception("invalid");String path="/s/"+shareId+"/api/v1/upload/"+endpoint;
            String nonce=String.valueOf(random.nextInt(900000)+100000),timestamp=String.valueOf(System.currentTimeMillis());
            String sign=digest("MD5",salt+"_"+path+"_"+nonce+"_"+timestamp+"_"+digest("MD5",signedBody)+"_"+listKey);
            java.net.URI target=base.resolve(path);if(!sameOrigin(target))throw new Exception("invalid");HttpURLConnection connection=(HttpURLConnection)target.toURL().openConnection();
            try{
                connection.setConnectTimeout(10000);connection.setReadTimeout(15000);connection.setInstanceFollowRedirects(false);connection.setRequestMethod(method);installCookies(connection,target);
                connection.setRequestProperty("Accept","application/json");connection.setRequestProperty("Cache-Control","no-cache");connection.setRequestProperty("Origin",origin);connection.setRequestProperty("Referer",origin+"/s/"+shareId);
                connection.setRequestProperty("authx","nonce="+nonce+"&timestamp="+timestamp+"&sign="+sign);
                // Collection guest APIs use their visitor cookie, never read-share Auth or a NAS session.
                if(!uploadToken.isEmpty()){if(uploadToken.length()>8192||uploadToken.indexOf('\r')>=0||uploadToken.indexOf('\n')>=0)throw new Exception("invalid");connection.setRequestProperty("x-share-upload-token",uploadToken);}
                if(endpoint.equals("file"))connection.setRequestProperty("x-share-upload-offset",String.valueOf(offset));
                if(payload!=null){connection.setDoOutput(true);connection.setRequestProperty("Content-Type",boundary.isEmpty()?"application/json":"multipart/form-data; boundary="+boundary);connection.setFixedLengthStreamingMode(payload.length);try(java.io.OutputStream output=connection.getOutputStream()){output.write(payload);}}
                int code=connection.getResponseCode();receiveCookies(connection,target);if(code==401||code==403)throw new Exception("auth");if(code!=200)throw new Exception("network");
                try(java.io.InputStream input=connection.getInputStream()){JSONObject response=new JSONObject(FeedTransport.readBody(input,16384));if(response.optInt("code",-1)==3000008||response.optInt("code",-1)==3000009)throw new Exception("auth");return response;}
            }finally{connection.disconnect();}
        }
        JSONObject json(String endpoint,JSONObject body)throws Exception{String raw=body.toString();return call(endpoint,"POST",raw.getBytes(StandardCharsets.UTF_8),android.net.Uri.decode(raw),"",0,"");}
        void upload(String filename,byte[] bytes)throws Exception{
            JSONObject detail;try{detail=json("detail",new JSONObject());}catch(Exception error){if("auth".equals(error.getMessage()))throw new ExpiredBeforeUpload();throw error;}if(detail.optInt("code",-1)!=0)throw new Exception("invalid");
            JSONObject precheck=json("precheck",new JSONObject().put("filename",filename).put("dir","mobile").put("size",bytes.length));
            JSONObject data=precheck.optJSONObject("data");if(precheck.optInt("code",-1)!=0||data==null)throw new Exception("invalid");
            String uploadToken=data.optString("uploadToken","");long offset=data.optLong("offset",0);if(uploadToken.isEmpty()||offset<0||offset>bytes.length)throw new Exception("invalid");
            if(offset<bytes.length){
                String boundary="ParcelRefresh"+java.util.UUID.randomUUID().toString().replace("-","");
                java.io.ByteArrayOutputStream form=new java.io.ByteArrayOutputStream();form.write(("--"+boundary+"\r\nContent-Disposition: form-data; name=\"file\"; filename=\""+filename+"\"\r\nContent-Type: application/json\r\n\r\n").getBytes(StandardCharsets.US_ASCII));form.write(bytes,(int)offset,bytes.length-(int)offset);form.write(("\r\n--"+boundary+"--\r\n").getBytes(StandardCharsets.US_ASCII));
                JSONObject uploaded=call("file","POST",form.toByteArray(),"{}",uploadToken,offset,boundary);int result=uploaded.optInt("code",-1);if(result!=0&&result!=3000018&&result!=3000019)throw new Exception("network");
            }
            JSONObject status=call("status","GET",null,"",uploadToken,0,"");JSONObject current=status.optJSONObject("data");
            if(status.optInt("code",-1)!=0||current==null||!"completed".equals(current.optString("status")))throw new Exception("upload_unconfirmed");
            if(current.has("file")&&!filename.equals(current.optString("file")))throw new Exception("invalid");if(current.has("size")&&current.optLong("size",-1)!=bytes.length)throw new Exception("invalid");if(current.has("offset")&&current.optLong("offset",-1)!=bytes.length)throw new Exception("invalid");
        }
    }
}
