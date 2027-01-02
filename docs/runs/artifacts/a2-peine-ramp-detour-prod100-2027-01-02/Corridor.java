import java.io.*;import java.util.*;import java.util.zip.*;
import org.matsim.api.core.v01.*;import org.matsim.api.core.v01.network.*;import org.matsim.api.core.v01.population.*;
import org.matsim.api.core.v01.events.*;import org.matsim.api.core.v01.events.handler.*;
import org.matsim.core.config.*;import org.matsim.core.config.groups.*;import org.matsim.core.controler.*;
import org.matsim.core.scenario.ScenarioUtils;import org.matsim.vehicles.*;import org.matsim.core.population.PopulationUtils;
import org.eqasim.core.components.config.EqasimConfigGroup;import org.eqasim.core.components.traffic.*;
import org.eqasim.core.components.travel_disutility.*;import org.eqasim.core.components.EqasimComponentsModule;
import org.matsim.core.router.costcalculators.OnlyTimeDependentTravelDisutilityFactory;
/** Local A2 Peine-Ost corridor: observed entry times and types of a production iteration, rerouted under varied queue rules.
 *  args: links.tsv trace.csv.gz outdir result.csv arm FIFO|PassingQ separate(true|false) rampKmh(0=as is) trucks(true|false) iterations qsimEndTime observedLinks.tsv (link ids of the trace) [trafficDynamics] */
public class Corridor{
 public static void main(String[] a)throws Exception{
  String arm=a[4];double ramp=Double.parseDouble(a[7]);boolean trucks=Boolean.parseBoolean(a[8]);int its=Integer.parseInt(a[9]);
  EqasimConfigGroup eq=new EqasimConfigGroup();eq.setCrossingPenalty(0);
  Config c=ConfigUtils.createConfig(eq);c.global().setRandomSeed(1234);c.global().setNumberOfThreads(2);
  c.controller().setOutputDirectory(a[2]);c.controller().setLastIteration(its);c.controller().setOverwriteFileSetting(OutputDirectoryHierarchy.OverwriteFileSetting.deleteDirectoryIfExists);
  c.controller().setWriteEventsInterval(0);c.controller().setWritePlansInterval(0);c.controller().setCreateGraphs(false);
  c.qsim().setMainModes(List.of("car","truck"));c.qsim().setLinkDynamics(QSimConfigGroup.LinkDynamics.valueOf(a[5]));
  c.qsim().setTrafficDynamics(QSimConfigGroup.TrafficDynamics.valueOf(a.length>12?a[12]:"queue"));c.qsim().setStuckTime(10);c.qsim().setEndTime(Double.parseDouble(a[10]));c.qsim().setNumberOfThreads(2);
  c.qsim().setVehiclesSource(QSimConfigGroup.VehiclesSource.fromVehiclesData);c.qsim().setUsePersonIdForMissingVehicleId(true);
  c.routing().setNetworkModes(List.of("car","truck"));c.routing().setRoutingRandomness(0);
  c.travelTimeCalculator().setAnalyzedModesAsString("car,truck");c.travelTimeCalculator().setSeparateModes(Boolean.parseBoolean(a[6]));
  c.replanning().setMaxAgentPlanMemorySize(1);
  for(String[] s:new String[][]{{"ReRoute","0.15"},{"KeepLastSelected","0.85"}}){var st=new ReplanningConfigGroup.StrategySettings();st.setStrategyName(s[0]);st.setWeight(Double.parseDouble(s[1]));c.replanning().addStrategySettings(st);}
  var ap=new ScoringConfigGroup.ActivityParams("x");ap.setScoringThisActivityAtAll(false);c.scoring().addActivityParams(ap);
  for(String m:List.of("car","truck"))c.scoring().addModeParams(new ScoringConfigGroup.ModeParams(m));
  Scenario sc=ScenarioUtils.createScenario(c);Network n=sc.getNetwork();NetworkFactory nf=n.getFactory();Map<String,Link> ls=new HashMap<>();
  Map<String,String[]> ob=new HashMap<>();for(String s:java.nio.file.Files.readAllLines(java.nio.file.Path.of(a[11]))){String[] f=s.split("\t");ob.put(f[0],f);}
  for(String s:java.nio.file.Files.readAllLines(java.nio.file.Path.of(a[0]))){String[] f=s.split("\t");
   for(int k=1;k<3;k++)if(!n.getNodes().containsKey(Id.createNodeId(f[k])))n.addNode(nf.createNode(Id.createNodeId(f[k]),new Coord(Double.parseDouble(f[1+2*k]),Double.parseDouble(f[2+2*k]))));
   Link l=nf.createLink(Id.createLinkId(f[0]),n.getNodes().get(Id.createNodeId(f[1])),n.getNodes().get(Id.createNodeId(f[2])));
   l.setLength(Double.parseDouble(f[7]));double v=Double.parseDouble(f[8]);if(ramp>0&&f[12].equals("motorway_link"))v=Math.min(v,ramp/3.6);l.setFreespeed(v);l.setCapacity(Double.parseDouble(f[9]));l.setNumberOfLanes(Double.parseDouble(f[10]));
   l.setAllowedModes(Set.of("car","truck"));l.getAttributes().putAttribute("crossingPenalty",Double.parseDouble(f[11]));n.addLink(l);ls.put(f[0],l);}
  for(Node o:new ArrayList<>(n.getNodes().values()))for(String d:List.of("s_","t_")){Node e=nf.createNode(Id.createNodeId(d+o.getId()),new Coord(o.getCoord().getX()+5,o.getCoord().getY()+5));n.addNode(e);
   Link l=d.equals("s_")?nf.createLink(Id.createLinkId(d+o.getId()),e,o):nf.createLink(Id.createLinkId(d+o.getId()),o,e);l.setLength(10);l.setFreespeed(30);l.setCapacity(1e6);l.setNumberOfLanes(50);l.setAllowedModes(Set.of("car","truck"));l.getAttributes().putAttribute("crossingPenalty",0.0);n.addLink(l);}
  // The router demands a strongly connected network: an unattractive return path (1e6 s per link) from every exit to every entry.
  Node hub=nf.createNode(Id.createNodeId("hub"),new Coord(0,0));n.addNode(hub);
  for(Node o:new ArrayList<>(n.getNodes().values())){String z=o.getId().toString();if(!z.startsWith("s_")&&!z.startsWith("t_"))continue;
   Link l=z.startsWith("t_")?nf.createLink(Id.createLinkId("h"+z),o,hub):nf.createLink(Id.createLinkId("h"+z),hub,o);l.setLength(1e6);l.setFreespeed(1);l.setCapacity(1e6);l.setAllowedModes(Set.of("car","truck"));l.getAttributes().putAttribute("crossingPenalty",0.0);n.addLink(l);}
  Vehicles vs=sc.getVehicles();VehicleType ct=vs.getFactory().createVehicleType(Id.create("car",VehicleType.class)),tt=vs.getFactory().createVehicleType(Id.create("heavy_truck",VehicleType.class));
  tt.setMaximumVelocity(80/3.6);tt.setLength(16.5);tt.setPcuEquivalents(3.5);ct.setNetworkMode("car");tt.setNetworkMode("truck");vs.addVehicleType(ct);vs.addVehicleType(tt);
  Map<String,List<String[]>> by=new LinkedHashMap<>();try(BufferedReader r=new BufferedReader(new InputStreamReader(new GZIPInputStream(new FileInputStream(a[1]))))){r.readLine();String s;while((s=r.readLine())!=null){String[] f=s.split(",");by.computeIfAbsent(f[0],k->new ArrayList<>()).add(f);}}
  PopulationFactory pf=sc.getPopulation().getFactory();int k=0;Map<Id<Person>,String> od=new HashMap<>();
  for(var e:by.entrySet()){boolean tr=e.getKey().endsWith(":truck");if(tr&&!trucks)continue;List<String[]> q=e.getValue();q.sort(Comparator.comparingDouble(f->Double.parseDouble(f[2])));
   for(int i=0;i<q.size();){int j=i;while(j+1<q.size()&&q.get(j+1)[2].equals(q.get(j)[3])&&ob.get(q.get(j+1)[1])[1].equals(ob.get(q.get(j)[1])[2]))j++;
    String x=ob.get(q.get(i)[1])[1],y=ob.get(q.get(j)[1])[2];double t=Double.parseDouble(q.get(i)[2]);i=j+1;if(t>=86400)continue;if(!n.getNodes().containsKey(Id.createNodeId(x))||!n.getNodes().containsKey(Id.createNodeId(y))){System.err.println("DROPPED trip without end node in this network: "+e.getKey());continue;}
    Person p=pf.createPerson(Id.createPersonId((tr?"t":"c")+k++));Plan pl=pf.createPlan();Activity ac=pf.createActivityFromLinkId("x",Id.createLinkId("s_"+x));ac.setEndTime(t);pl.addActivity(ac);
    Leg lg=pf.createLeg(tr?"truck":"car");pl.addLeg(lg);pl.addActivity(pf.createActivityFromLinkId("x",Id.createLinkId("t_"+y)));p.addPlan(pl);sc.getPopulation().addPerson(p);
    Vehicle v=vs.getFactory().createVehicle(Id.createVehicleId("v_"+p.getId()),tr?tt:ct);vs.addVehicle(v);VehicleUtils.insertVehicleIdsIntoPersonAttributes(p,Map.of(tr?"truck":"car",v.getId()));
    od.put(p.getId(),x+">"+y);}}
  Map<String,String> key=Map.of("312077","east_main","541630","east_ramp","541551","west_main","40002","west_ramp","329296763","east_main","270440712","east_ramp","270440684","west_main","332528603","west_ramp");
  PrintWriter w=new PrintWriter(new FileWriter(a[3]));w.println("arm,iteration,link,type,n");w.flush();
  Controler co=new Controler(sc);
  co.addOverridingModule(new EqasimTrafficModule());co.addOverridingQSimModule(new EqasimTrafficQSimModule());
  co.addOverridingModule(new AbstractModule(){public void install(){for(String m:List.of("car","truck"))addTravelDisutilityFactoryBinding(m).toInstance(new OnlyTimeDependentTravelDisutilityFactory());
   TreeMap<String,Integer> m=new TreeMap<>();
   addEventHandlerBinding().toInstance((LinkEnterEventHandler)e->{String z=key.get(e.getLinkId().toString());if(z!=null)m.merge(z+","+(e.getVehicleId().toString().startsWith("v_t")?"truck":"car"),1,Integer::sum);});
   addControllerListenerBinding().toInstance((org.matsim.core.controler.listener.IterationEndsListener)e->{m.forEach((u,x)->w.println(arm+","+e.getIteration()+","+u+","+x));m.clear();w.flush();});}});
  co.run();w.close();System.exit(0);
 }}
