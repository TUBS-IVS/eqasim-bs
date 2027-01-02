import java.io.*;import java.util.*;import java.util.zip.*;import java.nio.charset.*;
/** Single pass over a MATSim events stream (stdin): link travel times and the delay cars take behind trucks. */
public class Reduce{
 static final int BIN=900,NB=120;static final double VT=80/3.6;
 static String at(String s,String k){int a=s.indexOf(k);if(a<0)return null;a+=k.length();return s.substring(a,s.indexOf('"',a));}
 public static void main(String[] a)throws Exception{
  Map<String,Integer> ix=new HashMap<>();List<String> ids=new ArrayList<>();List<double[]> p=new ArrayList<>();
  for(String s:java.nio.file.Files.readAllLines(java.nio.file.Path.of(a[0]))){String[] f=s.split("\t");ix.put(f[0],ids.size());ids.add(f[0]);p.add(new double[]{Double.parseDouble(f[1]),Double.parseDouble(f[2]),Double.parseDouble(f[3]),Double.parseDouble(f[4])});}
  int n=ids.size();float[][] agg=new float[n][];// per bin: nCar,sumCar,nTruck,sumTruck,delay,heldDelay,nHeld
  double[] lastT=new double[n];Arrays.fill(lastT,-1e9);long[] over=new long[3];
  Map<String,double[]> on=new HashMap<>(1<<20);Map<Integer,Map<String,double[]>> trucks=new HashMap<>();
  PrintWriter tr=new PrintWriter(new OutputStreamWriter(new GZIPOutputStream(new FileOutputStream(a[1]+"_trace.csv.gz")),"UTF-8"));tr.println("vehicle,link,enter,leave");
  BufferedReader r=new BufferedReader(new InputStreamReader(System.in,StandardCharsets.ISO_8859_1),1<<20);String s;long unk=0;
  while((s=r.readLine())!=null){
   boolean en=s.contains("type=\"entered link\""),le=!en&&s.contains("type=\"left link\""),x=!en&&!le&&s.contains("type=\"vehicle leaves traffic\"");
   if(!en&&!le&&!x)continue;
   String v=at(s," vehicle=\"");double t=Double.parseDouble(at(s," time=\""));
   if(x){double[] o=on.remove(v);if(o!=null&&v.endsWith(":truck")){var m=trucks.get((int)o[0]);if(m!=null)m.remove(v);}continue;}
   Integer li=ix.get(at(s," link=\""));if(li==null){unk++;continue;}int l=li;boolean truck=v.endsWith(":truck");
   if(en){on.put(v,new double[]{l,t,lastT[l]});if(truck){lastT[l]=t;trucks.computeIfAbsent(l,k->new HashMap<>()).put(v,new double[]{t});}continue;}
   double[] o=on.remove(v);if(truck){var m=trucks.get(l);if(m!=null)m.remove(v);}
   if(o==null||(int)o[0]!=l)continue;
   double[] q=p.get(l);double tt=t-o[1];int b=Math.min(NB-1,(int)(o[1]/BIN));float[] g=agg[l];if(g==null)g=agg[l]=new float[NB*7];b*=7;
   if(truck){g[b+2]++;g[b+3]+=tt;}else{
    double free=q[0]/q[1]+q[2];g[b]++;g[b+1]+=tt;g[b+4]+=Math.max(0,tt-free);
    double tf=o[2]+q[0]/Math.min(VT,q[1])+q[2];double held=Math.min(t,tf)-(o[1]+free);if(held>0){g[b+5]+=held;g[b+6]++;}
    if(o[2]>-1e8){over[0]++;var m=trucks.get(l);if(m!=null)for(double[] z:m.values())if(z[0]<o[1]){over[1]++;break;}}}
   if(q[3]>0)tr.println(v+","+ids.get(l)+","+o[1]+","+t);
  }
  tr.close();
  PrintWriter w=new PrintWriter(new OutputStreamWriter(new GZIPOutputStream(new FileOutputStream(a[1]+"_agg.csv.gz")),"UTF-8"));w.println("link,bin,n_car,tt_car,n_truck,tt_truck,delay,held_delay,n_held");
  for(int l=0;l<n;l++)if(agg[l]!=null)for(int b=0;b<NB;b++){float[] g=agg[l];int k=b*7;if(g[k]+g[k+2]>0)w.println(ids.get(l)+","+b+","+(long)g[k]+","+g[k+1]+","+(long)g[k+2]+","+g[k+3]+","+g[k+4]+","+g[k+5]+","+(long)g[k+6]);}
  w.close();System.out.println("unknown-link events "+unk+"; car traversals after a truck "+over[0]+"; of these overtook a truck "+over[1]);
 }}
