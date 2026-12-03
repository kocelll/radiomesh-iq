#include "packet.hpp"
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QMessageAuthenticationCode>
#include <QJsonArray>
#include <QJsonDocument>
#include <QFile>
#include <QDir>
MeshHeader meshHeader(const QString& text){
    MeshHeader result;auto hex=text.toLatin1();if(hex.size()%2)return result;
    for(auto c:hex)if(!((c>='0' && c<='9') || (c>='a' && c<='f') || (c>='A' && c<='F')))return result;
    auto raw=QByteArray::fromHex(hex);if(raw.size()<3)return result;
    unsigned header=quint8(raw[0]);if(header>>6)return result;
    result.routeType=header&3;result.payloadType=(header>>2)&15;result.hasRegion=result.routeType==0 || result.routeType==3;
    int offset=result.hasRegion?5:1;if(raw.size()<=offset)return result;
    unsigned pathHeader=quint8(raw[offset]),size=(pathHeader>>6)+1,length=(pathHeader&63)*size;
    if(size>3 || length>64 || raw.size()<=offset+1+int(length))return result;
    for(unsigned i=0;i<length;i+=size)result.path.append(QString::fromLatin1(raw.mid(offset+1+i,size).toHex().toUpper()));
    result.payload=raw.mid(offset+1+length);
    if(result.hasRegion){result.scope=quint8(raw[1])|(quint16(quint8(raw[2]))<<8);result.transport2=quint8(raw[3])|(quint16(quint8(raw[4]))<<8);}
    result.valid=true;return result;
}
RegionResolver::RegionResolver(QStringList names){
    QStringList seen;for(auto name:names){name=name.trimmed();if(name.isEmpty() || name.startsWith('$'))continue;if(!name.startsWith('#'))name.prepend('#');if(seen.contains(name))continue;seen.append(name);candidates_.append({name,QCryptographicHash::hash(name.toUtf8(),QCryptographicHash::Sha256).left(16)});}
}
QJsonObject RegionResolver::enrich(QJsonObject record)const{
    if(record.value("proto").toString()!="meshcore")return record;
    for(auto field:{"mc_has_region","mc_region_code","mc_transport_code_2","mc_region_transport_hex","mc_region_names","mc_region_name"})record.remove(field);
    record["mc_region_status"]="nieustalony";auto header=meshHeader(record.value("raw_hex").toString());record["mc_header_valid"]=header.valid;if(!header.valid)return record;
    record["mc_has_region"]=header.hasRegion;record["mc_region_status"]=header.hasRegion?"z regionem":"bez regionu";
    QJsonArray path;for(const auto& hop:header.path)path.append(hop);record["mc_path_hex"]=path;
    if(!header.hasRegion)return record;
    record["mc_region_code"]=header.scope;record["mc_transport_code_2"]=header.transport2;
    record["mc_region_transport_hex"]=record.value("raw_hex").toString().mid(2,8).toLower();
    QJsonArray matches;QByteArray data(1,char(header.payloadType));data+=header.payload;
    auto match=[&](const Candidate& candidate){auto hash=QMessageAuthenticationCode::hash(data,candidate.key,QCryptographicHash::Sha256);auto code=quint8(hash[0])|(quint16(quint8(hash[1]))<<8);if(code==0)code=1;else if(code==65535)code=65534;if(code==header.scope)matches.append(candidate.name);};
    for(const auto& candidate:candidates_)match(candidate);
    auto channel=record.value("mc_channel").toString();bool known=false;for(const auto& candidate:candidates_)if(candidate.name==channel)known=true;
    if(channel.startsWith('#') && !known)match({channel,QCryptographicHash::hash(channel.toUtf8(),QCryptographicHash::Sha256).left(16)});
    record["mc_region_names"]=matches;if(matches.size()==1)record["mc_region_name"]=matches[0].toString();return record;
}
QString RegionResolver::label(const QJsonObject& record){
    if(record.value("proto").toString()!="meshcore")return "—";
    if(!record.value("mc_has_region").toBool())return record.value("mc_region_status").toString("nieustalony");
    auto matches=record.value("mc_region_names").toArray();QStringList names;for(auto value:matches){auto name=value.toString();if(name.startsWith('#'))name.remove(0,1);names.append(name);}
    auto label=names.size()==1?names.front():names.isEmpty()?QString("region nierozpoznany"):"niejednoznaczny: "+names.join(", ");
    return label+" · 0x"+QString("%1").arg(record.value("mc_region_code").toInt(),4,16,QChar('0')).toUpper();
}
QStringList publicRegionNames(){
    QStringList names={"#waw","#pl","#mazowsze","#warszawa","#polska","#local","#region"};for(auto code:{"ds","kp","ld","lb","lu","ma","mz","op","pk","pd","pm","sk","sl","wn","wp","zp"})names.append(QString("#pl-")+code);
    QFile catalog(QCoreApplication::applicationDirPath()+"/region-catalog.json");if(catalog.open(QIODevice::ReadOnly))for(auto code:QJsonDocument::fromJson(catalog.readAll()).object().value("codes").toArray())names.append("#"+code.toString());
    auto local=qEnvironmentVariable("LOCALAPPDATA");auto path=local.isEmpty()?QDir::homePath()+"/.local/share/radiomesh-iq/region-names.json":local+"/RadioMesh IQ/region-names.json";
    QFile custom(path);if(custom.open(QIODevice::ReadOnly))for(auto name:QJsonDocument::fromJson(custom.readAll()).array())names.append(name.toString());return names;
}
