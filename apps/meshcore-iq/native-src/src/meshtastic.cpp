#include "meshtastic.hpp"
#include "crypto.hpp"
#include <QJsonArray>
#include <QJsonDocument>
#include <QFile>
#include <QStringDecoder>
#include <QtEndian>
#include <map>
#include <stdexcept>
#include <cmath>
#include <bit>
namespace {
struct Field{int wire{};quint64 number{};QByteArray bytes;};
using Fields=std::map<unsigned,Field>;
bool varint(const QByteArray& data,qsizetype& p,quint64& value){value=0;for(unsigned shift=0;shift<70;shift+=7){if(p>=data.size())return false;auto byte=quint8(data[p++]);if(shift==63 && byte>1)return false;value|=quint64(byte&127)<<shift;if(!(byte&128))return true;}return false;}
bool protobuf(const QByteArray& data,Fields& fields){
    qsizetype p=0;unsigned count=0;while(p<data.size()){
        quint64 tag=0;if(!varint(data,p,tag) || !tag || (tag>>3)>536870911 || ++count>100)return false;
        Field f;f.wire=tag&7;unsigned id=tag>>3;quint64 size=0;
        if(f.wire==0){if(!varint(data,p,f.number))return false;}
        else if(f.wire==5 || f.wire==1){int n=f.wire==5?4:8;if(data.size()-p<n)return false;for(int i=0;i<n;++i)f.number|=quint64(quint8(data[p++]))<<(8*i);}
        else if(f.wire==2){if(!varint(data,p,size) || size>quint64(data.size()-p))return false;f.bytes=data.mid(p,qsizetype(size));p+=qsizetype(size);}
        else return false;
        // These messages contain only singular fields. Reject duplicate fields
        // instead of allowing ambiguous candidate decryptions.
        if(fields.contains(id))return false;fields.emplace(id,std::move(f));
    }return true;
}
bool utf8(const QByteArray& bytes,QString& text){QStringDecoder d(QStringDecoder::Utf8);text=d(bytes);if(d.hasError())return false;for(auto c:text)if(c.unicode()<32 && c!='\n' && c!='\r' && c!='\t')return false;return true;}
bool field(const Fields& f,unsigned id,int wire){auto i=f.find(id);return i!=f.end() && i->second.wire==wire;}
QString nodeId(quint32 id){return "!"+QString("%1").arg(id,8,16,QChar('0'));}
bool telemetry(const QByteArray& payload,QJsonObject& result){
    Fields envelope;if(!protobuf(payload,envelope))return false;
    if(envelope.contains(1) && !field(envelope,1,5))return false;
    unsigned variant=0;
    for(const auto& [id,value]:envelope)if(id!=1){if(variant || value.wire!=2)return false;variant=id;}
    if(variant!=2 && variant!=3 && variant!=5)return false;
    Fields metrics;if(!protobuf(envelope[variant].bytes,metrics) || metrics.empty())return false;
    QJsonObject values;QStringList parts;
    const std::map<unsigned,QString> device{{1,"battery_percent"},{2,"voltage_v"},{3,"channel_percent"},{4,"tx_percent"},{5,"uptime_seconds"}};
    const std::map<unsigned,QString> environment{{1,"temperature_c"},{2,"humidity_percent"},{3,"pressure_hpa"},{4,"gas_mohm"},{5,"voltage_v"},{6,"current_ma"},{7,"iaq"},{8,"distance_mm"},{9,"lux"},{13,"wind_direction_deg"},{14,"wind_ms"},{15,"weight_kg"},{16,"wind_gust_ms"},{19,"rain_1h_mm"},{20,"rain_24h_mm"},{21,"soil_percent"},{22,"soil_temperature_c"}};
    for(const auto& [id,value]:metrics){
        QString name;bool integer=false;
        if(variant==2){auto i=device.find(id);if(i==device.end())continue;name=i->second;integer=id==1 || id==5;}
        else if(variant==3){auto i=environment.find(id);if(i==environment.end())continue;name=i->second;integer=id==7 || id==13 || id==21;}
        else {if(id<1 || id>16)continue;name=QString("ch%1_%2").arg((id+1)/2).arg(id%2?"voltage_v":"current_ma");}
        if(value.wire!=(integer?0:5))return false;
        double number=integer?double(value.number):double(std::bit_cast<float>(quint32(value.number)));
        if(!std::isfinite(number) || (integer && value.number>0xffffffffULL))return false;
        values[name]=number;parts.append(name+": "+QString::number(number,'g',6));
    }
    if(values.isEmpty())return false;
    if(field(envelope,1,5))values["time"]=qint64(envelope[1].number);
    result["telemetry"]=values;result["mc_type"]="TELEMETRY_APP";result["summary"]=parts.join(" · ");return true;
}
bool decodeData(const QByteArray& plain,QJsonObject& result){
    Fields data;if(!protobuf(plain,data) || !field(data,1,0) || !field(data,2,2))return false;
    auto port=data[1].number;auto payload=data[2].bytes;QString text;
    for(auto [id,wire]:{std::pair<unsigned,int>{3,0},{4,5},{5,5},{6,5},{7,5},{8,5},{9,0},{10,2}})if(data.contains(id) && !field(data,id,wire))return false;
    result["portnum"]=qint64(port);result["payload_hex"]=QString::fromLatin1(payload.toHex());
    if(field(data,6,5))result["request_id"]=qint64(data[6].number);
    if(field(data,7,5))result["reply_id"]=qint64(data[7].number);
    if(port==1 || port==10 || port==11 || port==32 || port==66){if(payload.isEmpty() || !utf8(payload,text))return false;result["text"]=text;result["summary"]=text;result["mc_type"]=port==1?"TEXT_MESSAGE_APP":port==10?"DETECTION_SENSOR_APP":port==11?"ALERT_APP":port==32?"REPLY_APP":"RANGE_TEST_APP";}
    else if(port==3){
        Fields pos;if(!protobuf(payload,pos) || !field(pos,1,5) || !field(pos,2,5))return false;
        double lat=qint32(quint32(pos[1].number))*1e-7,lon=qint32(quint32(pos[2].number))*1e-7;
        if(std::abs(lat)>90 || std::abs(lon)>180)return false;
        result["lat"]=lat;result["lon"]=lon;if(field(pos,3,0))result["altitude"]=qint32(quint32(pos[3].number));
        result["mc_type"]="POSITION_APP";result["summary"]=QString("GPS: %1, %2").arg(lat,0,'f',6).arg(lon,0,'f',6);
    }else if(port==4){
        Fields user;if(!protobuf(payload,user) || !field(user,1,2) || !field(user,2,2))return false;
        QString id,name;if(!utf8(user[1].bytes,id) || !id.startsWith('!') || !utf8(user[2].bytes,name) || name.isEmpty())return false;
        result["mc_name"]=name.left(100);result["node_long"]=name.left(100);
        QString shortName;
        if(field(user,3,2) && utf8(user[3].bytes,shortName))result["node_short"]=shortName.left(24);
        if(field(user,5,0) && user[5].number<=255)result["hw"]=int(user[5].number);
        if(field(user,7,0) && user[7].number<=255)result["role"]=int(user[7].number);
        result["mc_type"]="NODEINFO_APP";result["summary"]=name;
    }else if(port==67){if(!telemetry(payload,result))return false;}
    else{
        // A known schema is required before accepting unauthenticated CTR.
        // Keep other application payloads as RAW rather than guessing a key.
        return false;
    }
    return true;
}
}
QByteArray meshtasticKey(QString value){
    value=value.trimmed();if(value.startsWith("0x",Qt::CaseInsensitive))value.remove(0,2);
    bool hex=value.size()==32 || value.size()==64;for(auto c:value)if(!QString("0123456789abcdefABCDEF").contains(c))hex=false;
    auto key=hex?QByteArray::fromHex(value.toLatin1()):QByteArray::fromBase64(value.toLatin1(),QByteArray::AbortOnBase64DecodingErrors);
    if(key.size()==1){auto index=quint8(key[0]);if(!index)return {};key=QByteArray::fromHex("d4f1bb3a20290759f0bcffabcf4e6901");key[15]=char(quint8(key[15])+index-1);}
    if(key.size()!=16 && key.size()!=32)throw std::runtime_error("Meshtastic: wymagany klucz 16/32 B lub skrót Base64 (AA==, AQ==, QQ==).");return key;
}
quint8 meshtasticChannelHash(const MeshChannel& channel){quint8 h=0;for(auto c:channel.name.toUtf8())h^=quint8(c);for(auto c:channel.key)h^=quint8(c);return h;}
QList<MeshChannel> loadMeshtasticChannels(const QString& path){
    QJsonObject config;if(!path.isEmpty()){QFile file(path);if(!file.open(QIODevice::ReadOnly) || file.size()>1024*1024)throw std::runtime_error("Nie można odczytać kanałów Meshtastic.");QJsonParseError e;auto d=QJsonDocument::fromJson(file.readAll(),&e);if(e.error!=QJsonParseError::NoError || !d.isObject() || !d.object().value("keys").isArray())throw std::runtime_error("Niepoprawny plik kanałów JSON.");config=d.object();}
    QList<MeshChannel> channels;
    if(config.value("try_default").toBool(true))for(auto name:{"LongFast","MediumFast","ShortFast","ShortSlow","MediumSlow","LongSlow","LongMod","LongTurbo","ShortTurbo"})channels.append({name,meshtasticKey("AQ==")});
    if(config.value("meshtastic_plaintext").toBool(true))channels.append(MeshChannel{"PLwaw",{}});
    if(config.value("meshtastic_wawtest").toBool(true))channels.append({"WAWtest",meshtasticKey("QQ==")});
    for(auto v:config.value("keys").toArray()){auto row=v.toObject();if(row.value("protocol").toString()!="meshtastic" || !row.value("enabled").toBool(true))continue;channels.append({row.value("name").toString("Kanał").left(100),meshtasticKey(row.value("key").toString())});}
    return channels;
}
QJsonObject MeshtasticDecoder::enrich(QJsonObject record)const{
    if(record.value("proto").toString()!="meshtastic")return record;
    auto hex=record.value("raw_hex").toString().toLatin1();if(hex.size()%2)return record;for(auto c:hex)if(!QByteArray("0123456789abcdefABCDEF").contains(c))return record;
    auto raw=QByteArray::fromHex(hex);if(raw.size()<=16 || raw.size()>255)return record;
    for(auto key:{"text","mc_name","mc_channel","lat","lon","altitude","telemetry","payload_decoded","portnum","payload_hex","reply_id","request_id"})record.remove(key);
    quint32 to=qFromLittleEndian<quint32>(raw.constData()),from=qFromLittleEndian<quint32>(raw.constData()+4),id=qFromLittleEndian<quint32>(raw.constData()+8);
    record["from"]=nodeId(from);record["to"]=to==0xffffffff?"broadcast":nodeId(to);record["packet_id"]=qint64(id);record["hop_limit"]=quint8(raw[12])&7;record["hop_start"]=quint8(raw[12])>>5;record["relay_node"]=quint8(raw[15]);record["channel_hash"]=quint8(raw[13]);
    record["decrypted"]=false;record["mc_identity_verified"]=false;record["confidence"]=record.value("phy_crc_valid").toBool()?"CRC PHY":"niezweryfikowana";record["mc_type"]="ENCRYPTED";
    QByteArray nonce(16,0);qToLittleEndian<quint64>(id,nonce.data());qToLittleEndian<quint32>(from,nonce.data()+8);
    QList<QJsonObject> matches;QList<QByteArray> used;
    for(const auto& channel:channels_){if(meshtasticChannelHash(channel)!=quint8(raw[13]) || used.contains(channel.key))continue;used.append(channel.key);
        auto plain=channel.key.isEmpty()?raw.mid(16):aesCtr(channel.key,nonce,raw.mid(16));QJsonObject data;
        if(!decodeData(plain,data))continue;
        data["mc_channel"]=channel.name;data["decrypted"]=!channel.key.isEmpty();data["payload_decoded"]=true;data["confidence"]=channel.key.isEmpty()?"odczyt jawny · bez MAC":"odczyt PSK · bez MAC";matches.append(data);
    }
    if(matches.size()!=1){record["mt_ambiguous"]=matches.size()>1;return record;}
    for(auto i=matches[0].begin();i!=matches[0].end();++i)record[i.key()]=i.value();return record;
}
