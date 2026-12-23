package com.familyparcel.app;

import java.nio.charset.StandardCharsets;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/** The only remote operation this client can sign. Keys are ASCII strings, never base64-decoded. */
final class RefreshCommand {
    final String id,deviceId,keyId,signature;
    final long issuedAt;
    RefreshCommand(String id,String deviceId,long issuedAt,String keyId,String key)throws Exception{
        if(!id.matches("[0-9a-f]{32}")||!deviceId.matches("[0-9a-f]{32}")||!keyId.matches("[0-9a-f]{16}")||!key.matches("[A-Za-z0-9_-]{43}")||issuedAt<1)throw new Exception("invalid");
        this.id=id;this.deviceId=deviceId;this.issuedAt=issuedAt;this.keyId=keyId;
        signature=sign(key,canonical(id,deviceId,issuedAt,keyId));
    }
    static String canonical(String id,String device,long seconds,String keyId){return "v1\nrefresh\n"+id+"\n"+device+"\n"+seconds+"\n"+keyId;}
    static String sign(String key,String message)throws Exception{
        Mac mac=Mac.getInstance("HmacSHA256");mac.init(new SecretKeySpec(key.getBytes(StandardCharsets.US_ASCII),"HmacSHA256"));
        StringBuilder hex=new StringBuilder();for(byte value:mac.doFinal(message.getBytes(StandardCharsets.US_ASCII)))hex.append(String.format(java.util.Locale.ROOT,"%02x",value&255));return hex.toString();
    }
    String filename(){return "refresh-"+id+".json";}
    byte[] bytes(){return ("{\"v\":1,\"op\":\"refresh\",\"request_id\":\""+id+"\",\"device_id\":\""+deviceId+"\",\"issued_at\":"+issuedAt+",\"key_id\":\""+keyId+"\",\"signature\":\""+signature+"\"}").getBytes(StandardCharsets.US_ASCII);}
}
