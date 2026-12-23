package com.familyparcel.app;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;

/** Order edits are drafts until the paired NAS accepts the explicit CAS write. */
final class PhoneOrderLogic {
    static final String[] MODES={"manual","name_asc","phone_asc","pending_desc"};
    static boolean mode(String value){for(String mode:MODES)if(mode.equals(value))return true;return false;}
    static String label(String value){switch(value){case "manual":return "自定义";case "name_asc":return "称呼";case "phone_asc":return "手机号";case "pending_desc":return "待取最多";default:return "NAS顺序";}}
    static boolean validIds(List<String> ids){if(ids==null||ids.size()>200)return false;HashSet<String> seen=new HashSet<>();for(String id:ids)if(id==null||!id.matches("[A-Za-z0-9_-]{1,100}")||!seen.add(id))return false;return true;}
    static List<String> move(List<String> original,String id,int target){
        if(!validIds(original))throw new IllegalArgumentException("invalid");ArrayList<String> draft=new ArrayList<>(original);int index=draft.indexOf(id);if(index<0)throw new IllegalArgumentException("invalid");
        int destination=Math.max(0,Math.min(draft.size()-1,target));draft.remove(index);draft.add(destination,id);return draft;
    }
    static boolean sameMembers(List<String> a,List<String> b){return validIds(a)&&validIds(b)&&a.size()==b.size()&&new HashSet<>(a).equals(new HashSet<>(b));}
}
