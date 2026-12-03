#include "advert.hpp"
#include "packet.hpp"
#include "monocypher-ed25519.h"
#include <QStringDecoder>
#include <QtEndian>
#include <cmath>
QJsonObject decodeMeshAdvert(QJsonObject record){
    if(record.value("proto").toString()!="meshcore")return record;
    auto header=meshHeader(record.value("raw_hex").toString());if(!header.valid || header.payloadType!=4)return record;
    for(auto key:{"mc_name","lat","lon","mc_pubkey","mc_advert_timestamp","mc_node_type"})record.remove(key);
    record["mc_type"]="ADVERT";record["mc_identity_verified"]=false;record["mc_signature_valid"]=false;record["confidence"]=record.value("phy_crc_valid").toBool()?"CRC PHY":"niezweryfikowana";
    const auto& body=header.payload;if(body.size()<101 || body.size()>132)return record;
    auto key=body.left(32),signature=body.mid(36,64),app=body.mid(100),message=body.left(36)+app;
    auto ptr=[](const QByteArray& a){return reinterpret_cast<const uint8_t*>(a.constData());};
    if(crypto_ed25519_check(ptr(signature),ptr(key),ptr(message),size_t(message.size()))!=0){record["summary"]="ADVERT: niepoprawny podpis";return record;}
    record["mc_signature_valid"]=true;
    int flags=quint8(app[0]),pos=1;double lat=0,lon=0;
    if(flags&0x10){if(app.size()<pos+8)return record;lat=qFromLittleEndian<qint32>(app.constData()+pos)*1e-6;lon=qFromLittleEndian<qint32>(app.constData()+pos+4)*1e-6;pos+=8;if(std::abs(lat)>90 || std::abs(lon)>180)return record;}
    if(flags&0x20)pos+=2;if(flags&0x40)pos+=2;if(pos>app.size())return record;
    QString name;if(flags&0x80){auto bytes=app.mid(pos);if(bytes.isEmpty() || bytes.contains('\0'))return record;QStringDecoder decoder(QStringDecoder::Utf8);name=decoder(bytes);if(decoder.hasError())return record;for(auto c:name)if(c.unicode()<32)return record;}
    record["mc_pubkey"]=QString::fromLatin1(key.toHex());record["from"]=QString("MC:")+QString::fromLatin1(key.left(4).toHex());
    record["mc_identity_verified"]=true;record["mc_advert_timestamp"]=qint64(qFromLittleEndian<quint32>(body.constData()+32));record["mc_node_type"]=flags&15;
    if(!name.isEmpty())record["mc_name"]=name;
    if(flags&0x10){record["lat"]=lat;record["lon"]=lon;}
    record["confidence"]="podpis ADVERT OK";record["summary"]=QString("%1 · %2%3").arg(name.isEmpty()?record.value("from").toString():name).arg((flags&15)==2?"repeater":(flags&15)==1?"companion":"węzeł").arg(flags&0x10?QString(" · GPS %1, %2").arg(lat,0,'f',6).arg(lon,0,'f',6):QString());return record;
}
