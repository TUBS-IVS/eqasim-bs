import java.io.*;import java.util.*;import java.util.concurrent.*;import java.util.stream.*;import java.util.zip.*;
/** Routes a fixed sample of the executed car legs through three travel-time fields and counts them at the BASt station links.
 *  Fields: P = production router view (mean of cars and trucks); C = car mean only; F = car mean without the delay behind trucks. */
public class Assign{
 static int N,M;static int[] fr,to,head,nxt;static double[] len,v,pen;static String[] st,id,hw;static float[][][] tt=new float[3][][];
 static BufferedReader gz(String f)throws Exception{return new BufferedReader(new InputStreamReader(new GZIPInputStream(new FileInputStream(f),1<<16)),1<<20);}
 static double c(int k,int l,double t){int b=Math.min(119,(int)(t/900));float[] g=tt[k][l];return g==null||g[b]<=0?len[l]/v[l]:g[b];}
 static int[] route(int k,int s,int d,double t0){ThreadLocal<?> x=null;double[] D=new double[N];Arrays.fill(D,1e18);int[] P=new int[N];PriorityQueue<double[]> q=new PriorityQueue<>((a,b)->Double.compare(a[0],b[0]));int o=to[s],e=fr[d];D[o]=t0;P[o]=-1;q.add(new double[]{t0,o});
  while(!q.isEmpty()){double[] a=q.poll();int n=(int)a[1];if(a[0]>D[n])continue;if(n==e)break;for(int l=head[n];l>=0;l=nxt[l]){double z=a[0]+c(k,l,a[0]);if(z<D[to[l]]){D[to[l]]=z;P[to[l]]=l;q.add(new double[]{z,to[l]});}}}
  if(D[e]>1e17)return null;ArrayList<Integer> r=new ArrayList<>();for(int n=e;P[n]>=0;n=fr[P[n]])r.add(P[n]);return r.stream().mapToInt(i->i).toArray();}
 public static void main(String[] a)throws Exception{
  var ls=java.nio.file.Files.readAllLines(java.nio.file.Path.of(a[0]));M=ls.size();fr=new int[M];to=new int[M];nxt=new int[M];len=new double[M];v=new double[M];pen=new double[M];st=new String[M];id=new String[M];hw=new String[M];Map<String,Integer> ix=new HashMap<>();
  for(int i=0;i<M;i++){String[] f=ls.get(i).split("\t");id[i]=f[0];ix.put(f[0],i);fr[i]=Integer.parseInt(f[1]);to[i]=Integer.parseInt(f[2]);N=Math.max(N,Math.max(fr[i],to[i])+1);len[i]=Double.parseDouble(f[3]);v[i]=Double.parseDouble(f[4]);pen[i]=Double.parseDouble(f[5]);st[i]=f[6];hw[i]=f[7];}
  head=new int[N];Arrays.fill(head,-1);for(int i=0;i<M;i++){nxt[i]=head[fr[i]];head[fr[i]]=i;}
  for(int k=0;k<3;k++)tt[k]=new float[M][];
  try(var r=gz(a[1])){r.readLine();String s;while((s=r.readLine())!=null){String[] f=s.split(",");Integer l=ix.get(f[0]);if(l==null)continue;int b=Integer.parseInt(f[1]);double nc=Double.parseDouble(f[2]),tc=Double.parseDouble(f[3]),nt=Double.parseDouble(f[4]),t2=Double.parseDouble(f[5]),h=Double.parseDouble(f[7]);
   for(int k=0;k<3;k++)if(tt[k][l]==null)tt[k][l]=new float[120];double free=len[l]/v[l]+pen[l];tt[0][l][b]=(float)((tc+t2)/(nc+nt));tt[1][l][b]=(float)(nc>0?tc/nc:free);tt[2][l][b]=(float)(nc>0?(tc-h)/nc:free);}}
  int every=Integer.parseInt(a[3]);List<double[]> od=new ArrayList<>();try(var r=gz(a[2])){String[] hd=r.readLine().split(";");var H=Arrays.asList(hd);int im=H.indexOf("mode"),is=H.indexOf("start_link"),ie=H.indexOf("end_link"),it=H.indexOf("dep_time"),idd=H.indexOf("distance");int c=0;String s;
   while((s=r.readLine())!=null){String[] f=s.split(";",-1);if(!f[im].equals("car"))continue;if(Double.parseDouble(f[idd])<5000)continue;if(c++%every!=0)continue;Integer x=ix.get(f[is]),y=ix.get(f[ie]);if(x==null||y==null||x.equals(y))continue;String[] h=f[it].split(":");od.add(new double[]{x,y,Integer.parseInt(h[0])*3600+Integer.parseInt(h[1])*60+Double.parseDouble(h[2])});}}
  System.err.println("sampled legs "+od.size());
  PrintWriter w=new PrintWriter(a[4]);w.println("field,link,station,volume_sample_scaled");for(int k=0;k<3;k++){int kk=k;double[] mot=new double[2];Map<Integer,Long> n=new ForkJoinPool(8).submit(()->od.parallelStream().flatMap(o->{int[] r=route(kk,(int)o[0],(int)o[1],o[2]);return r==null?Stream.<Integer>empty():Arrays.stream(r).boxed();}).collect(Collectors.groupingByConcurrent(i->i,Collectors.counting()))).get();
   for(var e:n.entrySet()){int l=e.getKey();mot[hw[l].startsWith("motorway")?0:1]+=e.getValue()*len[l]*every/1000;if(!st[l].equals("-")||Set.of("312077","541630","541551","40002").contains(id[l]))w.println("PCF".charAt(k)+","+id[l]+","+st[l]+","+e.getValue()*every);}
   System.out.printf("%s vkm motorway %.0f other %.0f%n","PCF".charAt(k),mot[0],mot[1]);}
  w.close();}}
