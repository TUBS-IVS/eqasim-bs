# car legs whose planned route uses a station link: person;dep;start;end;stations
BEGIN{while((getline l < S)>0){split(l,a," ");st[a[1]]=a[2]}}
/<person id=/{match($0,/id="[^"]*"/);p=substr($0,RSTART+4,RLENGTH-5)}
/<leg /{car=index($0,"mode=\"car\"")>0;if(car){match($0,/dep_time="[^"]*"/);d=substr($0,RSTART+10,RLENGTH-11)}}
car&&/<route type="links"/{match($0,/start_link="[^"]*"/);s=substr($0,RSTART+12,RLENGTH-13);match($0,/end_link="[^"]*"/);e=substr($0,RSTART+10,RLENGTH-11);
 r=$0;sub(/^[^>]*>/,"",r);sub(/<.*/,"",r);n=split(r,x," ");o="";for(i=1;i<=n;i++)if(x[i] in st)o=o st[x[i]] " ";if(o!="")print p";"d";"s";"e";"o}
