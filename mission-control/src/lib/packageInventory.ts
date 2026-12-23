// Read headers and the ZIP directory only. Never unpack or execute package contents.
export interface Inventory { platform:string; format:string; facts:[string,string][]; scope:string }
const read=async (file:File,start:number,size:number)=>{
  if(start<0 || size<0 || start+size>file.size) throw Error('Onvolledig bestand of ongeldige bestandsindeling.');
  return new DataView(await file.slice(start,start+size).arrayBuffer());
};
const u16=(v:DataView,i:number)=>v.getUint16(i,true);
const u32=(v:DataView,i:number)=>v.getUint32(i,true);
const unique=(values:string[])=>[...new Set(values)].sort().slice(0,20).join(', ') || 'Geen gevonden';
type Facts=Inventory['facts'];

async function directory(file:File) {
  const size=Math.min(file.size,65557);
  const tail=await read(file,file.size-size,size);
  let i=size-22;
  while(i>=0 && !(u32(tail,i)===0x06054b50 && i+22+u16(tail,i+20)===size)) i--;
  if(i<0) throw Error('Geen leesbare ZIP-inhoudsopgave. Kies een volledig pakket.');
  const count=u16(tail,i+10), length=u32(tail,i+12), offset=u32(tail,i+16);
  if(count===65535 || length>16*1024*1024 || u16(tail,i+4) || u16(tail,i+6))
    throw Error('ZIP64, gesplitste pakketten en inhoudsopgaven boven 16 MiB worden niet ondersteund.');
  if(offset+length>file.size-size+i)throw Error('Ongeldige positie van de inhoudsopgave.');
  const dir=await read(file,offset,length);
  const names:string[]=[];
  const decoder=new TextDecoder();
  let pos=0;
  for(let n=0;n<count;n++){
    if(pos+46>length || u32(dir,pos)!==0x02014b50) throw Error('Beschadigde inhoudsopgave.');
    const len=u16(dir,pos+28);
    const next=pos+46+len+u16(dir,pos+30)+u16(dir,pos+32);
    if(next>length || len>4096)throw Error('Ongeldige of te lange pakketnaam.');
    const name=decoder.decode(new Uint8Array(dir.buffer,pos+46,len));
    if(!name.endsWith('/'))names.push(name);
    pos=next;
  }
  return names;
}

async function windows(file:File,ext:string):Promise<Inventory>{
  const dos=await read(file,0,64);
  if(u16(dos,0)!==0x5a4d)throw Error('Geen geldig Windows PE-bestand.');
  const offset=u32(dos,60);
  const pe=await read(file,offset,24);
  if(u32(pe,0)!==0x4550)throw Error('De PE-kop ontbreekt.');
  const arch:Record<number,string>={332:'x86',34404:'x64',43620:'ARM64',452:'ARM'};
  const type=u16(pe,22)&0x2000?'DLL':'EXE';
  const sections=u16(pe,6), size=u16(pe,20);
  if(type!==ext.toUpperCase() || size<70 || !sections || offset+24+size+40*sections>file.size)
    throw Error('De extensie en de Windows-bestandsstructuur komen niet overeen.');
  const opt=await read(file,offset+24,size);
  if(![267,523].includes(u16(opt,0)))throw Error('Onbekende PE-indeling.');
  const system:Record<number,string>={2:'Grafische toepassing',3:'Console',1:'Native'};
  return {platform:'Windows',format:type,facts:[
    ['Architectuur',arch[u16(pe,4)] || 'Onbekend'],['Formaat',u16(opt,0)===523?'PE32+':'PE32'],
    ['Subsysteem',system[u16(opt,68)] || 'Overig'],['Secties',String(sections)]],
    scope:'Alleen de Windows-bestandskop is gelezen. Functies, herkomst en uitvoeringsgedrag zijn niet vastgesteld.'};
}

export async function inspectPackage(file:File):Promise<Inventory>{
  const ext=file.name.split('.').pop()?.toLowerCase() || '';
  if(ext==='exe'||ext==='dll')return windows(file,ext);
  if(!['apk','aab','ipa','msix','appx'].includes(ext))throw Error('Kies APK, AAB, IPA, EXE, DLL, MSIX of APPX.');
  const names=await directory(file);
  const count=(pattern:RegExp)=>String(names.filter(n=>pattern.test(n)).length);
  const facts:Facts=[['Bestanden',String(names.length)],['Afbeeldingen',count(/\.(png|webp|jpg|jpeg|gif|svg)$/i)]];
  const format=ext.toUpperCase();
  let platform:string;
  if(ext==='apk'||ext==='aab'){
    platform='Android';
    const manifest=ext==='apk'?'AndroidManifest.xml':'base/manifest/AndroidManifest.xml';
    if(!names.includes(manifest))throw Error('Het Android-manifest ontbreekt.');
    facts.push(['Manifest',manifest],['DEX-bestanden',count(/\.dex$/i)],['Native bibliotheken',count(/\.so$/i)],
      ['Doelarchitecturen',unique(names.flatMap(n=>n.match(/(?:^|\/)lib\/(arm64-v8a|armeabi-v7a|armeabi|x86_64|x86|riscv64)\//)?.slice(1)??[]))],
      ['Bronbestanden in res/',count(/(^|\/)res\//)],['Bestanden in assets/',count(/(^|\/)assets\//)]);
  } else if(ext==='ipa'){
    platform='iOS';
    const apps=count(/^Payload\/[^/]+\.app\/Info\.plist$/);
    if(apps==='0')throw Error('Geen iOS-app met Info.plist in Payload gevonden.');
    facts.push(['Appbundels',apps],['Frameworks',count(/\.framework\/Info\.plist$/)],['App-extensies',count(/\.appex\/Info\.plist$/)],
      ['Lokalisaties',unique(names.flatMap(n=>n.match(/\/([a-zA-Z-]{2,15})\.lproj\//)?.slice(1)??[]))]);
  } else {
    platform='Windows';
    if(!names.includes('AppxManifest.xml'))throw Error('AppxManifest.xml ontbreekt.');
    facts.push(['Manifest','AppxManifest.xml'],['Programma’s',count(/\.exe$/i)],['Bibliotheken',count(/\.dll$/i)]);
  }
  return {platform,format,facts,scope:'Alleen de pakketindeling en bestandsnamen zijn geteld. Manifestinhoud, schermen, rechten, ondertekening en gedrag zijn niet geverifieerd.'};
}
