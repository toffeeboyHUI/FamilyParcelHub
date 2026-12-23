package com.familyparcel.app;
public final class ProductImageUrlTest {
 public static void main(String[] args){
  String good="https://img.pddpic.com/synthetic-thumb.jpg";if(!good.equals(ProductImageUrl.safe(good)))throw new AssertionError("public artwork");
  for(String bad:new String[]{null,"http://img.pddpic.com/a","https://img.pddpic.com.evil.example/a","https://u@img.pddpic.com/a","https://img.pddpic.com:443/a","https://img.pddpic.com/a?cookie=x","https://img.pddpic.com/a#x","https://img.pddpic.com/a\n","data:image/png,x"})if(!ProductImageUrl.safe(bad).isEmpty())throw new AssertionError("unsafe URL");
  System.out.println("PASS 10 synthetic product image URL checks");
 }
}
