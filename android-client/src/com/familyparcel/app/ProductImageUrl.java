package com.familyparcel.app;
import java.net.URI;
final class ProductImageUrl {
    static String safe(String value) {
        if(value==null||value.length()>2048||value.isEmpty()||value.matches("(?s).*[\\x00-\\x20\\x7f\\\\].*"))return "";
        try{
            URI u=new URI(value);String h=u.getHost(),q=u.getRawQuery();
            if(!"https".equals(u.getScheme())||h==null||!(h.equals("img.pddpic.com")||h.equals("commimg.pddpic.com")||h.equals("funimg.pddpic.com")||h.equals("images.pinduoduo.com"))||!h.equals(u.getRawAuthority())||u.getRawFragment()!=null||u.getRawPath()==null||!u.getRawPath().startsWith("/")||q!=null&&q.toLowerCase(java.util.Locale.ROOT).matches(".*(?:token|cookie|authorization|session)=.*"))return "";
            return value;
        }catch(Exception invalid){return "";}
    }
}
